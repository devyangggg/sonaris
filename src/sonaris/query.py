"""Transient query processing and rights-gated catalogue promotion."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from .domain import SearchOptions
from .retrieval import rank


log = logging.getLogger(__name__)


class QueryCancelled(Exception):
    pass


def check_cancelled(repository, job_id: str) -> None:
    if repository.get_job(job_id).get("cancel_requested"):
        raise QueryCancelled()


def options_from_dict(value: dict) -> SearchOptions:
    return SearchOptions(
        aspects=tuple(value.get("aspects", SearchOptions().aspects)),
        weights=value.get("weights"), filters=value.get("filters"),
    )


def serialize_results(hits):
    return [asdict(hit) for hit in hits]


def authorized(rights, owner: str, *, lyrics: bool = False) -> bool:
    if not rights or not rights.verified or not owner or rights.owner_id != owner:
        return False
    p = rights.permissions
    if lyrics:
        return p.lyrics_analysis
    return p.catalogue_storage and p.catalogue_analysis and p.recommendation_visibility


def cleanup_job(repository, store, job: dict) -> None:
    """Purge objects only after the job is terminal and no worker can reclaim it."""
    for key in (job.get("audio_key"), job.get("lyrics_key")):
        if key:
            store.delete(key)
    repository.update_job(job["job_id"], {"audio_key": None, "lyrics_key": None, "cleanup_pending": False})


def expire_jobs(repository, store, now: float | None = None) -> int:
    expired = repository.list_expired_jobs(time.time() if now is None else now)
    count = 0
    for job in expired:
        if not repository.expire_job(job["job_id"], time.time() if now is None else now):
            continue
        try:
            cleanup_job(repository, store, job)
        except Exception:
            log.warning("Expired job %s cleanup failed; will retry", job["job_id"])
            continue
        repository.delete_job(job["job_id"])
        count += 1
    return count


def cleanup_terminal_jobs(repository, store) -> None:
    for job in repository.list_cleanup_jobs():
        try:
            cleanup_job(repository, store, job)
        except Exception:
            # Retain durable cleanup intent for the next iteration.
            continue


def process_job(repository, store, analyzer, job: dict) -> None:
    """Analyze once, rank the existing catalogue, then optionally enroll.

    The job's staged objects are purged even when analysis or promotion fails.
    If deletion itself fails their keys remain durable for a later expiry sweep.
    """
    job_id = job["job_id"]
    lease_token = job["lease_token"]
    terminal = {"status": "failed", "stage": "failed", "progress": 1.0,
                "error": {"code": "query_failed", "message": "Reference analysis or search failed."}}
    try:
        check_cancelled(repository, job_id)
        with TemporaryDirectory(prefix="sonaris-query-") as scratch:
            audio = Path(scratch) / "reference"
            store.download(job["audio_key"], audio)
            lyrics = None
            if job.get("lyrics_key"):
                request = job.get("enrollment") or {}
                rights = repository.get_rights(request.get("approved_rights_record_id", ""))
                with audio.open("rb") as source:
                    digest = hashlib.file_digest(source, "sha256").hexdigest()
                if not authorized(rights, request.get("owner_id", ""), lyrics=True) or getattr(rights, "approved_sha256", None) != digest:
                    raise ValueError("Lyrics rights do not match the uploaded recording")
                lyric_path = Path(scratch) / "lyrics"
                store.download(job["lyrics_key"], lyric_path)
                lyrics = lyric_path.read_text(encoding="utf-8")
            repository.update_job(job_id, {"stage": "analyzing", "progress": 0.2}, lease_token=lease_token)
            analysis = analyzer.analyze(audio, lyrics=lyrics)
            check_cancelled(repository, job_id)
            repository.update_job(job_id, {"stage": "ranking", "progress": 0.7}, lease_token=lease_token)
            try:
                hits = rank(analysis, repository.list_candidates(), options_from_dict(job["options"]),
                            exclude_sha256=analysis.sha256)
            except ValueError as exc:
                terminal["error"] = {"code": "no_comparable_aspects", "message": str(exc)}
                return
            enrollment = {"status": "not_requested"}
            request = job.get("enrollment") or {}
            if request.get("requested"):
                rights_id = request.get("approved_rights_record_id", "")
                rights = repository.get_rights(rights_id)
                if not authorized(rights, request.get("owner_id", "")) or getattr(rights, "approved_sha256", None) != analysis.sha256:
                    enrollment = {"status": "denied", "reason": "Approved matching rights are required."}
                else:
                    if not repository.begin_enrollment(job_id, lease_token=lease_token):
                        raise QueryCancelled()
                    repository.update_job(job_id, {"progress": 0.9}, lease_token=lease_token)
                    try:
                        track_id = repository.register_file(
                            audio, rights_id=rights_id, owner_id=request["owner_id"],
                            title=request.get("title", ""), artist=request.get("artist", ""),
                            analysis=analysis, enrollment=True, job_id=job_id, lease_token=lease_token,
                        )
                        enrollment = {"status": "enrolled", "track_id": track_id,
                                      "training_permitted": rights.permissions.model_training}
                    except Exception:
                        enrollment = {"status": "failed", "reason": "Catalogue enrollment failed."}
            terminal = {"status": "completed", "stage": "completed", "progress": 1.0,
                        "results": serialize_results(hits), "enrollment": enrollment, "error": None}
    except QueryCancelled:
        terminal = {"status": "cancelled", "stage": "cancelled", "progress": 1.0}
    except ValueError:
        terminal["error"] = {"code": "invalid_reference", "message": "Reference audio or search options are invalid."}
    except Exception as exc:
        log.error("Query job %s failed with %s", job_id, type(exc).__name__)
    finally:
        terminal["cleanup_pending"] = True
        if terminal["status"] == "cancelled":
            committed = repository.complete_cancelled_job(job_id, terminal, lease_token=lease_token)
        else:
            committed = repository.complete_job(job_id, terminal, lease_token=lease_token)
            if not committed:
                terminal = {"status": "cancelled", "stage": "cancelled", "progress": 1.0,
                            "cleanup_pending": True}
                committed = repository.complete_cancelled_job(job_id, terminal, lease_token=lease_token)
        if committed:
            try:
                cleanup_job(repository, store, job)
            except Exception:
                # A terminal job cannot be reclaimed; durable cleanup will be retried.
                pass
