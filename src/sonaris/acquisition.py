"""Acquire curator-approved recordings into the existing local catalogue.

Only a local administrator can run this CLI. It does not discover licenses or
approve rights; those records must exist before any network request is made.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from typing import Sequence

import numpy as np
import soundfile as sf

from .acquisition_manifest import AcquisitionEntry, approved_entry, load_manifest
from .catalogue import CatalogRepository
from .config import Settings
from .downloader import download
from .storage import LocalObjectStore

DEFAULT_CATALOGUE_BYTES = 2 * 1024**3
DEFAULT_FREE_BYTES = 2 * 1024**3
_JOB = re.compile(r"job-(\d+)-")


def _catalogue_bytes(store: LocalObjectStore) -> int:
    total = 0
    cursor = None
    while True:
        objects, cursor = store.list_object_sizes("catalog/", limit=1000, cursor=cursor)
        total += sum(size for _, size in objects)
        if cursor is None:
            return total


def _cleanup_dead_downloads(directory: Path) -> None:
    """Remove only our abandoned staging directories, never live workers' files."""
    if not directory.exists():
        return
    for path in directory.iterdir():
        match = _JOB.match(path.name)
        if not match or path.is_symlink() or not path.is_dir():
            continue
        pid = int(match.group(1))
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            shutil.rmtree(path)
        except PermissionError:
            pass  # Another process could still own this PID.


def _validate_audio(path: Path, max_duration_seconds: float) -> None:
    """Read every frame before publishing an original, without persisting decoded audio."""
    try:
        with sf.SoundFile(path) as source:
            if source.format not in {"WAV", "FLAC", "OGG"}:
                raise ValueError("Unsupported audio format; expected WAV, FLAC or OGG")
            if source.samplerate <= 0 or source.samplerate > 192000 or not 1 <= source.channels <= 8:
                raise ValueError("Unsupported audio sample rate or channel count")
            if source.frames <= 0 or source.frames / source.samplerate > max_duration_seconds:
                raise ValueError("Audio duration is empty or exceeds the duration limit")
            decoded = 0
            while True:
                block = source.read(65536, dtype="float32", always_2d=True)
                if not len(block):
                    break
                if not np.isfinite(block).all():
                    raise ValueError("Audio contains non-finite samples")
                decoded += len(block)
            if decoded != source.frames:
                raise ValueError("Audio ended before its declared duration")
    except (RuntimeError, sf.LibsndfileError) as exc:
        raise ValueError("Unable to decode audio file") from exc


def acquire_batch(
    entries: Sequence[AcquisitionEntry], repository: CatalogRepository, *,
    object_root: Path, allowed_hosts: set[str],
    max_catalogue_bytes: int = DEFAULT_CATALOGUE_BYTES,
    min_free_bytes: int = DEFAULT_FREE_BYTES,
    max_file_bytes: int = 100 * 1024**2,
    max_duration_seconds: float = 900,
    transfer=None,
    free_bytes=None,
) -> list[str]:
    """Register approved URLs one at a time; each successful item is durable."""
    if not entries or min(max_catalogue_bytes, max_file_bytes, max_duration_seconds) <= 0 or min_free_bytes < 0:
        raise ValueError("Positive size/duration limits and nonnegative free space are required")
    if not allowed_hosts or not isinstance(repository.object_store, LocalObjectStore):
        raise ValueError("Acquisition requires approved hosts and the private local object store")
    root = Path(object_root).resolve()
    if root != repository.object_store.root:
        raise ValueError("Object root differs from the catalogue's configured storage")
    disk_free = free_bytes or (lambda path: shutil.disk_usage(path).free)
    fetch = transfer or download
    # Fail before making any requests if any source lacks the required prior approval.
    for entry in entries:
        approved_entry(entry, repository.get_rights(entry.rights_id))
    staging_root = root.parent / "acquisition-tmp"
    staging_root.mkdir(mode=0o700, exist_ok=True)
    _cleanup_dead_downloads(staging_root)
    track_ids = []
    for entry in entries:
        used = _catalogue_bytes(repository.object_store)
        remaining = max_catalogue_bytes - used
        if remaining <= 0:
            raise ValueError("Catalogue audio quota is exhausted")
        with TemporaryDirectory(prefix=f"job-{os.getpid()}-", dir=staging_root) as scratch:
            path = Path(scratch) / "original"
            digest, size = fetch(
                entry.url, path, allowed_hosts=allowed_hosts,
                max_bytes=min(max_file_bytes, remaining), min_free_bytes=min_free_bytes,
                free_bytes=disk_free,
            )
            if not 0 < size <= min(max_file_bytes, remaining) or path.stat().st_size != size:
                raise ValueError("Downloaded size differs from the bounded file")
            with path.open("rb") as source:
                actual_digest = hashlib.file_digest(source, "sha256").hexdigest()
            if digest != actual_digest or (entry.sha256 and entry.sha256 != actual_digest):
                raise ValueError("Downloaded SHA-256 differs from the approved manifest")
            rights = repository.get_rights(entry.rights_id)
            approved_entry(entry, rights)
            if rights.approved_sha256 and rights.approved_sha256 != actual_digest:
                raise PermissionError("Approved recording hash differs from the downloaded file")
            _validate_audio(path, max_duration_seconds)
            # Registration copies the compressed original before deleting staging.
            if disk_free(root) - size < min_free_bytes:
                raise ValueError("Insufficient space to publish the downloaded original")
            if _catalogue_bytes(repository.object_store) + size > max_catalogue_bytes:
                raise ValueError("Catalogue audio quota would be exceeded")
            track_ids.append(repository.register_file(
                path, rights_id=entry.rights_id, title=entry.title,
                artist=entry.artist, owner_id=entry.owner_id,
            ))
    return track_ids


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="private JSON list of reviewed direct-download records")
    parser.add_argument("--database-url", required=True, help="existing local SQLite database")
    parser.add_argument("--object-root", type=Path, help="same local object root used by the CLI, API and worker")
    parser.add_argument("--allow-host", action="append", required=True, help="approved exact source hostname; repeatable")
    parser.add_argument("--max-catalogue-bytes", type=int, default=DEFAULT_CATALOGUE_BYTES)
    parser.add_argument("--min-free-bytes", type=int, default=DEFAULT_FREE_BYTES)
    args = parser.parse_args(argv)
    url = args.database_url
    if not url.startswith("sqlite:///") or url == "sqlite:///:memory:":
        raise ValueError("Acquisition requires an existing local SQLite database")
    database = Path(url.removeprefix("sqlite:///"))
    if not database.is_file():
        raise ValueError("Acquisition requires an existing local SQLite database")
    root = args.object_root or Path(os.environ.get("SONARIS_LOCAL_OBJECT_ROOT", str(database) + ".objects"))
    if not root.is_dir():
        raise ValueError("Acquisition requires the existing private local object root")
    entries = load_manifest(args.manifest)
    store = LocalObjectStore(root)
    repository = CatalogRepository(url, object_store=store)
    try:
        settings = Settings.from_env()
        tracks = acquire_batch(
            entries, repository, object_root=root,
            allowed_hosts={host.lower() for host in args.allow_host},
            max_catalogue_bytes=args.max_catalogue_bytes,
            min_free_bytes=args.min_free_bytes,
            max_file_bytes=settings.max_upload_bytes,
            max_duration_seconds=settings.max_duration_seconds,
        )
        print(json.dumps({
            "registered_tracks": tracks,
            "registered_sources": dict(sorted(Counter(entry.source_id for entry in entries).items())),
            "catalogue_bytes": _catalogue_bytes(store),
            "staging_bytes": sum(path.stat().st_size for path in
                                 (root.parent / "acquisition-tmp").rglob("*") if path.is_file()),
            "free_bytes": shutil.disk_usage(root).free,
        }))
    finally:
        repository.db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
