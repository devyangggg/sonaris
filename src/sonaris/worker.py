"""Run the separate durable query worker: python -m sonaris.worker."""
from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from .analyzer import Analyzer
from .catalogue import CatalogRepository
from .config import Settings
from .domain import ANALYSIS_VERSION
from .query import cleanup_terminal_jobs, expire_jobs, process_job
from .storage import LocalObjectStore, ObjectStore

log = logging.getLogger(__name__)


def run_once(repository, store, analyzer, worker_id: str) -> bool:
    now = time.time()
    repository.recover_jobs(now)
    cleanup_terminal_jobs(repository, store)
    expire_jobs(repository, store, now)
    # Long lease covers bounded decoding and analysis; crashed jobs are retried later.
    job = repository.claim_job(worker_id, now, lease_seconds=3600)
    if job is not None:
        process_job(repository, store, analyzer, job)
        return True
    repository.recover_analysis_jobs(now)
    job = repository.claim_analysis_job(worker_id, now, lease_seconds=3600)
    if job is None:
        return False
    job_id = job["job_id"]
    lease_token = job["lease_token"]
    try:
        if job["version"] != ANALYSIS_VERSION:
            repository.update_analysis_job(job_id, {
                "status": "failed", "stage": "stale_version", "progress": 1.0,
                "error": {"code": "stale_version", "message": "Requeue for the active analysis version."},
            }, lease_token=lease_token)
            return True
        repository.update_analysis_job(job_id, {"stage": "analyzing", "progress": 0.2}, lease_token=lease_token)
        with TemporaryDirectory(prefix="sonaris-analysis-") as scratch:
            path = Path(scratch) / "original"
            repository.download_track(job["track_id"], path)
            analysis = analyzer.analyze(path)
            repository.save_analysis(job["track_id"], analysis, job_id=job_id, lease_token=lease_token)
        repository.update_analysis_job(job_id, {"status": "completed", "stage": "completed", "progress": 1.0}, lease_token=lease_token)
    except PermissionError:
        raise
    except Exception:
        repository.update_analysis_job(job_id, {"status": "failed", "stage": "failed", "progress": 1.0,
                                               "error": {"code": "analysis_failed", "message": "Catalogue analysis failed."}}, lease_token=lease_token)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Process local Sonaris query jobs")
    parser.add_argument("--once", action="store_true", help="Process at most one job")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    args = parser.parse_args()
    if args.poll_seconds <= 0:
        parser.error("--poll-seconds must be positive")
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    separator = None
    if settings.separator == "demucs":
        from .demucs_separator import DemucsSeparator

        separator = DemucsSeparator(device=settings.demucs_device)
    local_root = os.environ.get("SONARIS_LOCAL_OBJECT_ROOT")
    if local_root and settings.database_url.startswith("sqlite:///"):
        store = LocalObjectStore(Path(local_root))
    else:
        store = ObjectStore(settings.s3_bucket, endpoint_url=settings.s3_endpoint_url,
                            region_name=settings.s3_region, access_key=settings.s3_access_key,
                            secret_key=settings.s3_secret_key)
    repository = CatalogRepository(settings.database_url, object_store=store)
    repository.init_schema()
    analyzer = Analyzer(separator=separator, max_duration_s=settings.max_duration_seconds,
                        max_bytes=settings.max_upload_bytes)
    worker_id = uuid4().hex
    next_reconcile = 0.0
    catalog_cursor = query_cursor = None
    while True:
        try:
            if time.monotonic() >= next_reconcile:
                catalog_cursor = repository.reconcile_objects(cursor=catalog_cursor)["cursor"]
                query_cursor = repository.reconcile_query_objects(cursor=query_cursor)["cursor"]
                next_reconcile = time.monotonic() + (0 if catalog_cursor or query_cursor else 3600)
            worked = run_once(repository, store, analyzer, worker_id)
        except Exception:
            log.exception("Worker iteration failed; durable jobs will be retried")
            worked = False
        if args.once:
            break
        if not worked:
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
