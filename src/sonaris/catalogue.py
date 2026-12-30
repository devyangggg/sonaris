"""Rights-aware persistent catalogue and durable local job repository."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from sonaris.domain import (
    ANALYSIS_VERSION,
    Analysis,
    AspectFeature,
    Candidate,
    Permissions,
    RightsRecord,
    SearchHit,
    SearchOptions,
    TOP_RESULTS,
)
from sonaris.ann import ApproximateIndex
from sonaris.retrieval import rank
from sonaris.storage import LocalObjectStore, ObjectStore


def _json(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False, sort_keys=True)


def _analysis(value):
    return Analysis(sha256=value["sha256"], duration_s=value["duration_s"], version=value["version"], features={
        k: AspectFeature(aspect=v["aspect"], state=v["state"], vector=tuple(v["vector"]) if v["vector"] is not None else None, descriptors=v["descriptors"], version=v["version"], quality=tuple(v.get("quality", ())))
        for k, v in value["features"].items()
    }, recording_fingerprint=value.get("recording_fingerprint"))


class CatalogRepository:
    def __init__(self, database_url: str, *, object_store=None):
        self.database_url = database_url
        self.sqlite = database_url.startswith("sqlite:")
        self._lock = threading.RLock()
        self._index = None
        self._index_revision = None
        if self.sqlite:
            path = database_url.removeprefix("sqlite:///")
            if path == database_url:
                raise ValueError("SQLite URL must start with sqlite:///")
            if object_store is None:
                configured_root = os.environ.get("SONARIS_LOCAL_OBJECT_ROOT")
                if configured_root is not None:
                    configured_url = os.environ.get("SONARIS_DATABASE_URL", "")
                    prefix = "sqlite:///"
                    configured_path = configured_url.removeprefix(prefix)
                    matches = (
                        configured_url.startswith(prefix)
                        and path not in ("", ":memory:")
                        and configured_path not in ("", ":memory:")
                        and Path(path).resolve() == Path(configured_path).resolve()
                    )
                    if not matches:
                        raise ValueError("SONARIS_LOCAL_OBJECT_ROOT requires a matching SQLite SONARIS_DATABASE_URL")
                default_root = path + ".objects" if path != ":memory:" else ".sonaris-objects"
                root = Path(configured_root if configured_root is not None else default_root)
                object_store = LocalObjectStore(root)
            self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
        else:
            import psycopg
            from psycopg.rows import dict_row
            self.db = psycopg.connect(database_url.replace("postgresql+psycopg://", "postgresql://", 1), autocommit=True, row_factory=dict_row)
            if object_store is None:
                from sonaris.config import Settings
                settings = Settings.from_env()
                object_store = ObjectStore(settings.s3_bucket, endpoint_url=settings.s3_endpoint_url, region_name=settings.s3_region, access_key=settings.s3_access_key, secret_key=settings.s3_secret_key)
        self.object_store = object_store

    def _execute(self, sql, args=()):
        return self.db.execute(sql if self.sqlite else sql.replace("?", "%s"), args)

    @contextmanager
    def _transaction(self):
        with self._lock:
            self._execute("BEGIN IMMEDIATE" if self.sqlite else "BEGIN")
            try:
                yield
            except BaseException:
                self._execute("ROLLBACK")
                raise
            else:
                self._execute("COMMIT")

    def init_schema(self):
        vector = "TEXT" if self.sqlite else "vector"
        with self._transaction():
            if not self.sqlite:
                self._execute("CREATE EXTENSION IF NOT EXISTS vector")
            for statement in [
                "CREATE TABLE IF NOT EXISTS catalogue_revision (id INTEGER PRIMARY KEY CHECK (id=1), revision BIGINT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS rights (rights_id TEXT PRIMARY KEY, data TEXT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS assets (sha256 TEXT PRIMARY KEY, object_key TEXT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS tracks (track_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL REFERENCES assets(sha256), rights_id TEXT NOT NULL REFERENCES rights(rights_id), title TEXT NOT NULL, artist TEXT NOT NULL, UNIQUE(sha256, rights_id))",
                "CREATE TABLE IF NOT EXISTS analyses (track_id TEXT NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE, version TEXT NOT NULL, data TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(track_id, version))",
                f"CREATE TABLE IF NOT EXISTS embeddings (track_id TEXT NOT NULL, analysis_version TEXT NOT NULL, aspect TEXT NOT NULL, feature_version TEXT NOT NULL, vector {vector} NOT NULL, PRIMARY KEY(track_id, analysis_version, aspect), FOREIGN KEY(track_id, analysis_version) REFERENCES analyses(track_id, version) ON DELETE CASCADE)",
                "CREATE TABLE IF NOT EXISTS query_jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL, expires_at DOUBLE PRECISION NOT NULL, lease_until DOUBLE PRECISION)",
                "CREATE INDEX IF NOT EXISTS query_jobs_claim ON query_jobs(status, lease_until)",
                "CREATE TABLE IF NOT EXISTS analysis_jobs (id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE, version TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL, lease_until DOUBLE PRECISION)",
                "CREATE INDEX IF NOT EXISTS analysis_jobs_claim ON analysis_jobs(status, lease_until)",
                "CREATE TABLE IF NOT EXISTS feedback (profile_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, track_id TEXT NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE, data TEXT NOT NULL, PRIMARY KEY(profile_id, idempotency_key))",
            ]:
                self._execute(statement)
            self._execute("INSERT INTO catalogue_revision(id,revision) VALUES (1,0) ON CONFLICT(id) DO NOTHING")
        self.reconcile_objects()
        self.reconcile_query_objects()

    def reconcile_objects(self, *, grace_seconds: float = 86400, limit: int = 1000, cursor: str | None = None) -> dict:
        if grace_seconds < 0 or not 1 <= limit <= 1000:
            raise ValueError("invalid reconciliation grace or limit")
        objects, next_cursor = self.object_store.list_objects("catalog/", limit=limit, cursor=cursor)
        cutoff = time.time() - grace_seconds
        deleted = 0
        for key, modified in objects:
            if modified > cutoff:
                continue
            with self._transaction():
                if not self.sqlite:
                    self._execute("LOCK TABLE assets IN EXCLUSIVE MODE")
                if not self._execute("SELECT sha256 FROM assets WHERE object_key=?", (key,)).fetchone():
                    self.object_store.delete(key)
                    deleted += 1
        return {"deleted": deleted, "cursor": next_cursor}

    def reconcile_query_objects(self, *, grace_seconds: float = 3600, limit: int = 1000, cursor: str | None = None) -> dict:
        if grace_seconds < 0 or not 1 <= limit <= 1000:
            raise ValueError("invalid reconciliation grace or limit")
        objects, next_cursor = self.object_store.list_objects("queries/", limit=limit, cursor=cursor)
        cutoff = time.time() - grace_seconds
        deleted = 0
        for key, modified in objects:
            if modified > cutoff:
                continue
            with self._transaction():
                if not self.sqlite:
                    self._execute("LOCK TABLE query_jobs IN SHARE ROW EXCLUSIVE MODE")
                    expression = "payload::jsonb ->> 'audio_key'=? OR payload::jsonb ->> 'lyrics_key'=?"
                else:
                    expression = "json_extract(payload, '$.audio_key')=? OR json_extract(payload, '$.lyrics_key')=?"
                if not self._execute(f"SELECT id FROM query_jobs WHERE {expression} LIMIT 1", (key, key)).fetchone():
                    self.object_store.delete(key)
                    deleted += 1
        return {"deleted": deleted, "cursor": next_cursor}

    def approve_rights(self, rights: RightsRecord):
        if not rights.rights_id or not rights.source_id or not rights.owner_id or not rights.license_identifier or not rights.evidence:
            raise ValueError("rights require identity, license and evidence")
        if type(rights.verified) is not bool or any(type(value) is not bool for value in asdict(rights.permissions).values()):
            raise ValueError("rights verification and permissions must be booleans")
        with self._transaction():
            self._execute("INSERT INTO rights(rights_id,data) VALUES (?,?) ON CONFLICT(rights_id) DO UPDATE SET data=excluded.data", (rights.rights_id, _json(asdict(rights))))
            self._bump_revision()

    def get_rights(self, rights_id: str) -> RightsRecord | None:
        with self._lock:
            row = self._execute("SELECT data FROM rights WHERE rights_id=?", (rights_id,)).fetchone()
        if not row:
            return None
        data = json.loads(row["data"])
        data["permissions"] = Permissions(**data["permissions"])
        return RightsRecord(**data)

    def _eligible(self, rights_id, owner_id=None):
        rights = self.get_rights(rights_id)
        if not rights or not rights.verified or (owner_id is not None and rights.owner_id != owner_id):
            raise PermissionError("rights record is missing, unverified, or belongs to another owner")
        p = rights.permissions
        if not (p.catalogue_storage and p.catalogue_analysis and p.recommendation_visibility):
            raise PermissionError("catalogue storage, analysis and recommendation permissions are required")
        return rights

    def register_file(self, path: Path, *, rights_id: str, title: str, artist: str, owner_id: str, analysis: Analysis | None = None, enrollment: bool = False, job_id: str | None = None, lease_token: str | None = None) -> str:
        rights = self._eligible(rights_id, owner_id)
        path = Path(path)
        if analysis is None:
            import soundfile as sf

            from sonaris.config import Settings

            settings = Settings.from_env()
            if not 0 < path.stat().st_size <= settings.max_upload_bytes:
                raise ValueError("Audio file is empty or exceeds the size limit")
            try:
                info = sf.info(path)
            except (RuntimeError, sf.LibsndfileError) as exc:
                raise ValueError("Unable to probe audio file") from exc
            if info.format not in {"WAV", "FLAC", "OGG"}:
                raise ValueError("Unsupported audio format; expected WAV, FLAC or OGG")
            if info.samplerate <= 0 or info.samplerate > 192000 or not 1 <= info.channels <= 8:
                raise ValueError("Unsupported audio sample rate or channel count")
            if info.frames <= 0 or info.frames / info.samplerate > settings.max_duration_seconds:
                raise ValueError("Audio duration is empty or exceeds the duration limit")
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        if enrollment and (not rights.approved_sha256 or rights.approved_sha256 != digest):
            raise PermissionError("enrollment requires a preapproved hash matching the original")
        if analysis is not None:
            if analysis.sha256 != digest:
                raise ValueError("analysis does not match original file")
            if not rights.permissions.lyrics_analysis and (feature := analysis.features.get("lyrics")) is not None and feature.vector is not None:
                raise PermissionError("lyrics analysis is not permitted")
        key = f"catalog/{digest}"
        with self._transaction():
            if not self.sqlite:
                self._execute("LOCK TABLE assets IN EXCLUSIVE MODE")
            uploaded = False
            try:
                if job_id is not None:
                    job = self._check_job_lease("query_jobs", job_id, lease_token)
                    if not enrollment or job.get("stage") != "enrolling":
                        raise PermissionError("job has not entered enrollment")
                rights = self._eligible(rights_id, owner_id)
                if enrollment and (not rights.approved_sha256 or rights.approved_sha256 != digest):
                    raise PermissionError("enrollment requires a preapproved hash matching the original")
                if analysis is not None and not rights.permissions.lyrics_analysis and (feature := analysis.features.get("lyrics")) is not None and feature.vector is not None:
                    raise PermissionError("lyrics analysis is not permitted")
                existing = self._execute("SELECT track_id FROM tracks WHERE sha256=? AND rights_id=?", (digest, rights_id)).fetchone()
                asset = self._execute("SELECT object_key FROM assets WHERE sha256=?", (digest,)).fetchone()
                repaired = False
                if asset:
                    if not self.object_store.exists(asset["object_key"]):
                        self.object_store.upload(path, asset["object_key"])
                        repaired = True
                else:
                    self.object_store.upload(path, key)
                    uploaded = True
                    self._execute("INSERT INTO assets VALUES (?,?)", (digest, key))
                if existing:
                    track_id = existing["track_id"]
                else:
                    track_id = str(uuid.uuid4())
                    self._execute("INSERT INTO tracks VALUES (?,?,?,?,?)", (track_id, digest, rights_id, title, artist))
                if analysis is not None:
                    if not (existing and repaired and self._execute("SELECT track_id FROM analyses WHERE track_id=? AND version=?", (track_id, analysis.version)).fetchone()):
                        self._save_analysis(track_id, analysis)
                        self._execute("UPDATE analysis_jobs SET status='completed' WHERE track_id=? AND version=? AND status='queued'", (track_id, analysis.version))
                elif not self._execute("SELECT track_id FROM analyses WHERE track_id=? AND version=?", (track_id, ANALYSIS_VERSION)).fetchone():
                    self._enqueue_analysis_job(str(uuid.uuid4()), track_id, ANALYSIS_VERSION)
                if job_id is not None:
                    self._check_job_lease("query_jobs", job_id, lease_token)
                return track_id
            except BaseException:
                if uploaded:
                    self.object_store.delete(key)
                raise

    def _bump_revision(self):
        self._execute("UPDATE catalogue_revision SET revision=revision+1 WHERE id=1")

    def _save_analysis(self, track_id, analysis):
        track = self._execute("SELECT sha256 FROM tracks WHERE track_id=?", (track_id,)).fetchone()
        if not track:
            raise KeyError(track_id)
        if track["sha256"] != analysis.sha256:
            raise ValueError("analysis does not match original file")
        data = _json(asdict(analysis))
        self._execute("INSERT INTO analyses VALUES (?,?,?,?) ON CONFLICT(track_id,version) DO UPDATE SET data=excluded.data, created_at=excluded.created_at", (track_id, analysis.version, data, time.time()))
        self._execute("DELETE FROM embeddings WHERE track_id=? AND analysis_version=?", (track_id, analysis.version))
        for aspect, feature in analysis.features.items():
            if feature.vector is not None:
                self._execute("INSERT INTO embeddings VALUES (?,?,?,?,?)", (track_id, analysis.version, aspect, feature.version, _json(feature.vector)))
        self._bump_revision()

    def save_analysis(self, track_id: str, analysis: Analysis, *, job_id: str | None = None, lease_token: str | None = None, expected_analysis: Analysis | None = None):
        with self._transaction():
            if job_id is not None:
                job = self._check_job_lease("analysis_jobs", job_id, lease_token)
                if job["track_id"] != track_id:
                    raise PermissionError("analysis job belongs to a different track")
            track_sql = "SELECT rights_id FROM tracks WHERE track_id=?"
            if expected_analysis is not None and not self.sqlite:
                track_sql += " FOR UPDATE"
            row = self._execute(track_sql, (track_id,)).fetchone()
            if not row:
                raise KeyError(track_id)
            if expected_analysis is not None and not self.sqlite:
                self._execute("SELECT rights_id FROM rights WHERE rights_id=? FOR UPDATE", (row["rights_id"],)).fetchone()
            rights = self._eligible(row["rights_id"])
            if not rights.permissions.lyrics_analysis and (feature := analysis.features.get("lyrics")) is not None and feature.vector is not None:
                raise PermissionError("lyrics analysis is not permitted")
            if expected_analysis is not None:
                sql = "SELECT data FROM analyses WHERE track_id=? AND version=?"
                if not self.sqlite:
                    sql += " FOR UPDATE"
                current = self._execute(sql, (track_id, analysis.version)).fetchone()
                if current is None or _analysis(json.loads(current["data"])) != expected_analysis:
                    return False
            self._save_analysis(track_id, analysis)
            if job_id is not None:
                self._check_job_lease("analysis_jobs", job_id, lease_token)
            return True

    def get_candidate(self, track_id: str) -> Candidate | None:
        with self._lock:
            row = self._execute("SELECT t.*, a.data AS analysis_data, r.data AS rights_data FROM tracks t JOIN rights r ON r.rights_id=t.rights_id JOIN analyses a ON a.track_id=t.track_id AND a.version=? WHERE t.track_id=?", (ANALYSIS_VERSION, track_id)).fetchone()
        if not row:
            return None
        rights = json.loads(row["rights_data"])
        permissions = Permissions(**rights["permissions"])
        if not (rights["verified"] and permissions.catalogue_storage and permissions.catalogue_analysis and permissions.recommendation_visibility):
            return None
        return Candidate(track_id=row["track_id"], sha256=row["sha256"], title=row["title"], artist=row["artist"], analysis=_analysis(json.loads(row["analysis_data"])), rights=permissions)

    def list_candidates(self) -> list[Candidate]:
        with self._lock:
            ids = [row["track_id"] for row in self._execute("SELECT track_id FROM tracks ORDER BY track_id").fetchall()]
        return [candidate for track_id in ids if (candidate := self.get_candidate(track_id)) is not None]

    def search(self, reference: Analysis, options: SearchOptions, *, exclude_sha256: str | None = None, exclude_track_id: str | None = None) -> list[SearchHit]:
        # Validate even when the index has no comparable entries.
        rank(reference, (), options, exclude_sha256=exclude_sha256, exclude_track_id=exclude_track_id)
        if any(key != "exclude_same_recording" for key in (options.filters or {})):
            return rank(reference, self.list_candidates(), options, exclude_sha256=exclude_sha256, exclude_track_id=exclude_track_id)

        with self._lock:
            while True:
                revision = self._execute("SELECT revision FROM catalogue_revision WHERE id=1").fetchone()["revision"]
                if self._index is not None and revision == self._index_revision:
                    index = self._index
                    break
                index = ApproximateIndex(self.list_candidates())
                current = self._execute("SELECT revision FROM catalogue_revision WHERE id=1").fetchone()["revision"]
                if current == revision:
                    self._index = index
                    self._index_revision = revision
                    break

        candidates = {}
        k = 40
        while True:
            for track_id in index.search(reference, options, k) - candidates.keys():
                candidates[track_id] = self.get_candidate(track_id)
            hits = rank(reference, (candidate for candidate in candidates.values() if candidate is not None), options,
                        exclude_sha256=exclude_sha256, exclude_track_id=exclude_track_id)
            if len(hits) >= TOP_RESULTS or k >= index.max_k:
                return hits
            k *= 2

    def get_track(self, track_id: str) -> dict | None:
        with self._lock:
            row = self._execute("SELECT t.*, r.data AS rights_data, (SELECT 1 FROM analyses a WHERE a.track_id=t.track_id AND a.version=?) AS analyzed, (SELECT status FROM analysis_jobs j WHERE j.track_id=t.track_id AND j.version=? AND j.status IN ('queued','processing','failed') ORDER BY CASE status WHEN 'processing' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, id DESC LIMIT 1) AS job_status FROM tracks t JOIN rights r ON r.rights_id=t.rights_id WHERE t.track_id=?", (ANALYSIS_VERSION, ANALYSIS_VERSION, track_id)).fetchone()
        if not row:
            return None
        rights = json.loads(row["rights_data"])
        permissions = Permissions(**rights["permissions"])
        if not (rights["verified"] and permissions.catalogue_storage and permissions.catalogue_analysis and permissions.recommendation_visibility):
            return None
        status = "ready" if row["analyzed"] else row["job_status"] or "not_run"
        return {"track_id": row["track_id"], "sha256": row["sha256"], "title": row["title"], "artist": row["artist"], "rights": asdict(permissions), "analysis_status": status}

    def list_tracks(self):
        with self._lock:
            ids = [row["track_id"] for row in self._execute("SELECT track_id FROM tracks ORDER BY track_id").fetchall()]
        return [track for track_id in ids if (track := self.get_track(track_id)) is not None]

    def delete_track(self, track_id: str):
        with self._transaction():
            if not self.sqlite:
                self._execute("LOCK TABLE assets IN EXCLUSIVE MODE")
            row = self._execute("SELECT sha256 FROM tracks WHERE track_id=?", (track_id,)).fetchone()
            if not row:
                return
            self._execute("DELETE FROM tracks WHERE track_id=?", (track_id,))
            self._bump_revision()
            if not self._execute("SELECT track_id FROM tracks WHERE sha256=? LIMIT 1", (row["sha256"],)).fetchone():
                asset = self._execute("SELECT object_key FROM assets WHERE sha256=?", (row["sha256"],)).fetchone()
                self.object_store.delete(asset["object_key"])
                self._execute("DELETE FROM assets WHERE sha256=?", (row["sha256"],))

    def download_track(self, track_id: str, path: Path):
        with self._lock:
            row = self._execute("SELECT t.rights_id, a.object_key FROM tracks t JOIN assets a ON a.sha256=t.sha256 WHERE t.track_id=?", (track_id,)).fetchone()
            if not row:
                raise KeyError(track_id)
            self._eligible(row["rights_id"])
            self.object_store.download(row["object_key"], path)

    @staticmethod
    def _job(row):
        if not row:
            return None
        data = json.loads(row["payload"])
        data.update(id=row["id"], job_id=row["id"], status=row["status"], expires_at=row["expires_at"], lease_until=row["lease_until"])
        return data

    def create_job(self, job_id: str, payload: dict):
        data = dict(payload)
        status = data.get("status", "queued")
        expiry = float(data["expires_at"])
        with self._transaction():
            self._execute("INSERT INTO query_jobs VALUES (?,?,?,?,?)", (job_id, _json(data), status, expiry, data.get("lease_until")))

    def finalize_staging(self, job_id: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._job(self._execute(sql, (job_id,)).fetchone())
            if data is None or data["status"] != "staging" or data["expires_at"] <= now:
                return False
            data["status"] = "queued"
            self._execute("UPDATE query_jobs SET payload=?,status=? WHERE id=?", (_json(data), data["status"], job_id))
            return True

    def get_job(self, job_id: str) -> dict | None:
        with self._lock:
            return self._job(self._execute("SELECT * FROM query_jobs WHERE id=?", (job_id,)).fetchone())

    def _check_job_lease(self, table: str, job_id: str, lease_token: str | None, now: float | None = None):
        sql = f"SELECT * FROM {table} WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
        row = self._execute(sql, (job_id,)).fetchone()
        data = self._job(row) if table == "query_jobs" else self._analysis_job(row)
        if not data:
            raise KeyError(job_id)
        current = time.time() if now is None else now
        if data["status"] != "processing" or not lease_token or data.get("lease_token") != lease_token or data.get("lease_until") is None or data["lease_until"] <= current:
            raise PermissionError("job lease expired or belongs to another worker")
        return data

    def update_job(self, job_id: str, fields: dict, *, lease_token: str | None = None, now: float | None = None):
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._job(self._execute(sql, (job_id,)).fetchone())
            if data is None:
                raise KeyError(job_id)
            current = time.time() if now is None else now
            expired_for_sweep = data["expires_at"] <= current and (data.get("lease_until") is None or data["lease_until"] <= current)
            if lease_token is not None or (data["status"] == "processing" and not expired_for_sweep):
                self._check_job_lease("query_jobs", job_id, lease_token, now)
            data.update(fields)
            self._execute("UPDATE query_jobs SET payload=?,status=?,expires_at=?,lease_until=? WHERE id=?", (_json(data), data["status"], float(data["expires_at"]), data.get("lease_until"), job_id))

    def claim_job(self, worker_id: str = "worker", now: float | None = None, lease_seconds: float = 300) -> dict | None:
        now = time.time() if now is None else now
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE status='queued' AND expires_at>? ORDER BY id LIMIT 1" + (" FOR UPDATE SKIP LOCKED" if not self.sqlite else "")
            data = self._job(self._execute(sql, (now,)).fetchone())
            if data is None:
                return None
            data.update(status="processing", lease_owner=worker_id, lease_token=str(uuid.uuid4()), lease_until=now + lease_seconds)
            self._execute("UPDATE query_jobs SET payload=?,status=?,lease_until=? WHERE id=?", (_json(data), data["status"], data["lease_until"], data["id"]))
            return data

    def recover_jobs(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        with self._transaction():
            result = self._execute("UPDATE query_jobs SET status='queued', lease_until=NULL WHERE status='processing' AND lease_until<=?", (now,))
            return result.rowcount

    def list_expired_jobs(self, now: float) -> list[dict]:
        with self._lock:
            return [self._job(row) for row in self._execute("SELECT * FROM query_jobs WHERE expires_at<=? ORDER BY id", (now,)).fetchall()]

    def expire_job(self, job_id: str, now: float) -> bool:
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._job(self._execute(sql, (job_id,)).fetchone())
            if data is None or data["expires_at"] > now:
                return False
            if data["status"] == "processing" and data.get("lease_until") is not None and data["lease_until"] > now:
                return False
            data.update(status="expired", cleanup_pending=True, lease_until=None)
            self._execute("UPDATE query_jobs SET payload=?, status=?, lease_until=NULL WHERE id=?", (_json(data), data["status"], job_id))
            return True

    def list_cleanup_jobs(self) -> list[dict]:
        with self._lock:
            rows = self._execute("SELECT * FROM query_jobs WHERE status NOT IN ('queued','processing') ORDER BY id").fetchall()
            return [job for row in rows if (job := self._job(row)).get("cleanup_pending")]

    def delete_job(self, job_id: str, *, lease_token: str | None = None):
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._job(self._execute(sql, (job_id,)).fetchone())
            if data is None:
                return
            now = time.time()
            expired_for_sweep = data["expires_at"] <= now and (data.get("lease_until") is None or data["lease_until"] <= now)
            if lease_token is not None or (data["status"] == "processing" and not expired_for_sweep):
                self._check_job_lease("query_jobs", job_id, lease_token, now)
            self._execute("DELETE FROM query_jobs WHERE id=?", (job_id,))

    def request_cancel(self, job_id: str) -> str:
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._job(self._execute(sql, (job_id,)).fetchone())
            if data is None:
                raise KeyError(job_id)
            if data.get("stage") in ("enrolling", "cleanup", "cleanup_failed"):
                return data["stage"]
            if data["status"] in ("queued", "processing"):
                data["cancel_requested"] = True
                self._execute("UPDATE query_jobs SET payload=? WHERE id=?", (_json(data), job_id))
            return data["status"]

    def begin_enrollment(self, job_id: str, *, lease_token: str | None = None, now: float | None = None) -> bool:
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._job(self._execute(sql, (job_id,)).fetchone())
            if data is None:
                raise KeyError(job_id)
            if data["status"] != "processing" or data.get("cancel_requested"):
                return False
            self._check_job_lease("query_jobs", job_id, lease_token, now)
            data["stage"] = "enrolling"
            self._execute("UPDATE query_jobs SET payload=? WHERE id=?", (_json(data), job_id))
            return True

    def complete_job(self, job_id: str, fields: dict, *, lease_token: str | None = None, now: float | None = None) -> bool:
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._job(self._execute(sql, (job_id,)).fetchone())
            if data is None:
                raise KeyError(job_id)
            if data["status"] != "processing" or data.get("cancel_requested"):
                return False
            self._check_job_lease("query_jobs", job_id, lease_token, now)
            data.update(fields)
            self._execute("UPDATE query_jobs SET payload=?, status=?, expires_at=?, lease_until=? WHERE id=?", (_json(data), data["status"], float(data["expires_at"]), data.get("lease_until"), job_id))
            return True

    def complete_cancelled_job(self, job_id: str, fields: dict, *, lease_token: str | None = None, now: float | None = None) -> bool:
        with self._transaction():
            data = self._check_job_lease("query_jobs", job_id, lease_token, now)
            if not data.get("cancel_requested"):
                return False
            data.update(fields)
            self._execute("UPDATE query_jobs SET payload=?, status=?, expires_at=?, lease_until=? WHERE id=?", (_json(data), data["status"], float(data["expires_at"]), data.get("lease_until"), job_id))
            return True

    def begin_completion(self, job_id: str, *, lease_token: str | None = None, now: float | None = None) -> bool:
        with self._transaction():
            sql = "SELECT * FROM query_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._job(self._execute(sql, (job_id,)).fetchone())
            if data is None:
                raise KeyError(job_id)
            if data["status"] != "processing" or data.get("cancel_requested"):
                return False
            self._check_job_lease("query_jobs", job_id, lease_token, now)
            data["stage"] = "cleanup"
            self._execute("UPDATE query_jobs SET payload=? WHERE id=?", (_json(data), job_id))
            return True

    @staticmethod
    def _analysis_job(row):
        if not row:
            return None
        data = json.loads(row["payload"])
        data.update(id=row["id"], job_id=row["id"], track_id=row["track_id"], version=row["version"], status=row["status"], lease_until=row["lease_until"])
        return data

    def _enqueue_analysis_job(self, job_id: str, track_id: str, version: str) -> str:
        if not self.sqlite:
            self._execute("LOCK TABLE analysis_jobs IN EXCLUSIVE MODE")
        row = self._execute("SELECT rights_id FROM tracks WHERE track_id=?", (track_id,)).fetchone()
        if not row:
            raise KeyError(track_id)
        self._eligible(row["rights_id"])
        existing = self._execute("SELECT id FROM analysis_jobs WHERE track_id=? AND version=? AND status IN ('queued','processing')", (track_id, version)).fetchone()
        if existing:
            return existing["id"]
        self._execute("INSERT INTO analysis_jobs VALUES (?,?,?,?,?,?)", (job_id, track_id, version, "{}", "queued", None))
        return job_id

    def enqueue_analysis_job(self, job_id: str, track_id: str, version: str = ANALYSIS_VERSION) -> str:
        with self._transaction():
            return self._enqueue_analysis_job(job_id, track_id, version)

    def get_analysis_job(self, job_id: str) -> dict | None:
        with self._lock:
            return self._analysis_job(self._execute("SELECT * FROM analysis_jobs WHERE id=?", (job_id,)).fetchone())

    def claim_analysis_job(self, worker_id: str = "worker", now: float | None = None, lease_seconds: float = 300) -> dict | None:
        now = time.time() if now is None else now
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        with self._transaction():
            sql = "SELECT * FROM analysis_jobs WHERE status='queued' ORDER BY id LIMIT 1" + (" FOR UPDATE SKIP LOCKED" if not self.sqlite else "")
            data = self._analysis_job(self._execute(sql).fetchone())
            if data is None:
                return None
            data.update(status="processing", lease_owner=worker_id, lease_token=str(uuid.uuid4()), lease_until=now + lease_seconds)
            self._execute("UPDATE analysis_jobs SET payload=?,status=?,lease_until=? WHERE id=?", (_json(data), data["status"], data["lease_until"], data["id"]))
            return data

    def update_analysis_job(self, job_id: str, fields: dict, *, lease_token: str | None = None, now: float | None = None):
        with self._transaction():
            sql = "SELECT * FROM analysis_jobs WHERE id=?" + (" FOR UPDATE" if not self.sqlite else "")
            data = self._analysis_job(self._execute(sql, (job_id,)).fetchone())
            if data is None:
                raise KeyError(job_id)
            if lease_token is not None or data["status"] == "processing":
                self._check_job_lease("analysis_jobs", job_id, lease_token, now)
            data.update(fields)
            self._execute("UPDATE analysis_jobs SET payload=?,status=?,lease_until=? WHERE id=?", (_json(data), data["status"], data.get("lease_until"), job_id))

    def recover_analysis_jobs(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        with self._transaction():
            result = self._execute("UPDATE analysis_jobs SET status='queued', lease_until=NULL WHERE status='processing' AND lease_until<=?", (now,))
            return result.rowcount

    def record_feedback(self, event: dict):
        with self._transaction():
            self._execute("INSERT INTO feedback VALUES (?,?,?,?) ON CONFLICT(profile_id,idempotency_key) DO NOTHING", (event["profile_id"], event["idempotency_key"], event["track_id"], _json(event)))

    def get_profile(self, profile_id: str) -> dict:
        with self._lock:
            events = [json.loads(row["data"]) for row in self._execute("SELECT data FROM feedback WHERE profile_id=? ORDER BY idempotency_key", (profile_id,)).fetchall()]
        return {"profile_id": profile_id, "events": events, "observation_count": len(events)}

    def delete_profile(self, profile_id: str):
        with self._transaction():
            self._execute("DELETE FROM feedback WHERE profile_id=?", (profile_id,))
