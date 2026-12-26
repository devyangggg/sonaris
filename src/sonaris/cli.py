"""Local administrative commands for reviewed rights and approved manifests."""
import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sonaris.audio import decode
from sonaris.catalogue import CatalogRepository
from sonaris.config import Settings
from sonaris.domain import ANALYSIS_VERSION, Permissions, RightsRecord
from sonaris.fingerprint import fingerprint_samples


def backfill_fingerprints(repo, settings):
    candidates = [candidate for candidate in repo.list_candidates()
                  if candidate.analysis.recording_fingerprint is None]
    if not candidates:
        return 0

    # Check object sizes before downloading so scratch use stays within the configured limit.
    wanted = {f"catalog/{candidate.sha256}" for candidate in candidates}
    sizes = {}
    cursor = None
    while wanted:
        objects, cursor = repo.object_store.list_object_sizes("catalog/", limit=1000, cursor=cursor)
        for key, size in objects:
            if key in wanted:
                sizes[key] = size
                wanted.remove(key)
        if cursor is None:
            break

    fingerprints = {}
    updated = 0
    with TemporaryDirectory(prefix="sonaris-fingerprint-") as scratch:
        path = Path(scratch) / "original"
        for candidate in candidates:
            current = repo.get_candidate(candidate.track_id)
            if current is None or current.analysis.recording_fingerprint is not None:
                continue
            digest = current.sha256
            if digest not in fingerprints:
                size = sizes.get(f"catalog/{digest}")
                if size is None or not 0 < size <= settings.max_upload_bytes:
                    raise ValueError(f"Catalogue original for {current.track_id} is missing or exceeds the size limit")
                try:
                    repo.download_track(current.track_id, path)
                    audio = decode(path, max_duration_s=settings.max_duration_seconds,
                                   max_bytes=settings.max_upload_bytes)
                except (KeyError, PermissionError):
                    continue
                finally:
                    path.unlink(missing_ok=True)
                if audio.sha256 != digest:
                    raise ValueError(f"Catalogue original for {current.track_id} does not match its hash")
                fingerprints[digest] = fingerprint_samples(audio.samples, audio.sample_rate)
            fingerprint = fingerprints[digest]
            if fingerprint is None:
                continue
            try:
                updated += repo.save_analysis(
                    current.track_id, replace(current.analysis, recording_fingerprint=fingerprint),
                    expected_analysis=current.analysis,
                )
            except (KeyError, PermissionError):
                continue
    return updated


def main(argv=None):
    parser = argparse.ArgumentParser(prog="sonaris")
    parser.add_argument("--database-url", default=None)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-db")
    rights = commands.add_parser("approve-rights", help="store a locally reviewed JSON rights record")
    rights.add_argument("record", type=Path)
    rights.add_argument("--approved-file", type=Path, help="bind upload approval to these exact bytes")
    manifest = commands.add_parser("register-manifest", help="register approved local assets from a JSON manifest")
    manifest.add_argument("manifest", type=Path)
    remove = commands.add_parser("delete-track")
    remove.add_argument("track_id")
    commands.add_parser("list-tracks")
    commands.add_parser("backfill-fingerprints", help="fingerprint eligible existing analyses without rerunning separation")
    reindex = commands.add_parser("reindex-catalogue", help="queue eligible tracks missing the active analysis version")
    reindex.add_argument("--refresh-stems", action="store_true",
                         help="also reanalyze active-version tracks with missing drum input")
    args = parser.parse_args(argv)
    repo = CatalogRepository(args.database_url or Settings.from_env().database_url)
    repo.init_schema()
    if args.command == "approve-rights":
        data = json.loads(args.record.read_text())
        if args.approved_file is not None:
            with args.approved_file.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
            if data.get("approved_sha256") not in (None, digest):
                raise ValueError("approved-file hash differs from the rights record")
            data["approved_sha256"] = digest
        data["permissions"] = Permissions(**data.get("permissions", {}))
        if data.get("verified") is not True:
            raise ValueError("reviewed rights record must explicitly set verified to true")
        repo.approve_rights(RightsRecord(**data))
    elif args.command == "register-manifest":
        items = json.loads(args.manifest.read_text())
        if not isinstance(items, list):
            raise ValueError("manifest must be a JSON array")
        for item in items:
            path = Path(item["path"])
            if not path.is_absolute():
                path = args.manifest.parent / path
            track_id = repo.register_file(path, rights_id=item["rights_id"], title=item["title"], artist=item["artist"], owner_id=item["owner_id"])
            print(track_id)
    elif args.command == "delete-track":
        repo.delete_track(args.track_id)
    elif args.command == "list-tracks":
        print(json.dumps(repo.list_tracks(), indent=2))
    elif args.command == "backfill-fingerprints":
        print(json.dumps({"updated_tracks": backfill_fingerprints(repo, Settings.from_env())}))
    elif args.command == "reindex-catalogue":
        pending = []
        for track in repo.list_tracks():
            candidate = repo.get_candidate(track["track_id"])
            drums = candidate.analysis.features.get("drums") if candidate is not None else None
            if candidate is None or (args.refresh_stems and drums is not None
                                     and drums.state == "missing_input"):
                pending.append(track["track_id"])
        for track_id in pending:
            repo.enqueue_analysis_job(uuid4().hex, track_id, ANALYSIS_VERSION)
        print(json.dumps({"analysis_version": ANALYSIS_VERSION, "pending_tracks": len(pending)}))


if __name__ == "__main__":
    main()
