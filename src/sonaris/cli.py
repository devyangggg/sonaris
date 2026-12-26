"""Local administrative commands for reviewed rights and approved manifests."""
import argparse
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from sonaris.catalogue import CatalogRepository
from sonaris.config import Settings
from sonaris.domain import ANALYSIS_VERSION, Permissions, RightsRecord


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
