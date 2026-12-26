import time

import pytest

from sonaris.analyzer import Analyzer
from sonaris.catalogue import CatalogRepository
from sonaris.query import expire_jobs, process_job
from sonaris.storage import LocalObjectStore
from sonaris.worker import run_once


def test_queued_cancellation_and_expiry_cleanup(tmp_path):
    store = LocalObjectStore(tmp_path / "objects")
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}", object_store=store)
    repo.init_schema()
    path = tmp_path / "input"
    path.write_bytes(b"transient")
    now = time.time()
    for name, expiry in (("cancel", now + 60), ("expired", now - 1)):
        key = f"queries/{name}/audio"
        store.upload(path, key)
        repo.create_job(name, {"status": "queued", "stage": "queued", "progress": 0.0,
                               "audio_key": key, "options": {}, "expires_at": expiry})
    assert repo.request_cancel("cancel") == "queued"
    assert run_once(repo, store, Analyzer(), "worker")
    assert repo.get_job("cancel")["status"] == "cancelled"
    assert repo.get_job("expired") is None
    assert not list((store.root / "queries").rglob("audio"))


def test_interrupted_cleanup_retries_without_reanalysis(tmp_path):
    class FailingStore(LocalObjectStore):
        fail = True

        def delete(self, key):
            if self.fail:
                self.fail = False
                raise OSError("temporary object store outage")
            super().delete(key)

    store = FailingStore(tmp_path / "objects")
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}", object_store=store)
    repo.init_schema()
    path = tmp_path / "input"
    path.write_bytes(b"bad audio")
    store.upload(path, "queries/retry/audio")
    repo.create_job("retry", {"status": "queued", "stage": "queued", "progress": 0.0,
                              "audio_key": "queries/retry/audio", "options": {},
                              "expires_at": time.time() + 10000})
    job = repo.claim_job("first", lease_seconds=3600)
    process_job(repo, store, Analyzer(), job)
    assert repo.get_job("retry")["status"] == "failed"
    assert repo.get_job("retry")["cleanup_pending"] is True
    assert (store.root / "queries/retry/audio").exists()
    run_once(repo, store, Analyzer(), "second")
    assert repo.get_job("retry")["cleanup_pending"] is False
    assert not (store.root / "queries/retry/audio").exists()


def test_stale_worker_cannot_delete_new_claims_media(tmp_path):
    store = LocalObjectStore(tmp_path / "objects")
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}", object_store=store)
    repo.init_schema()
    path = tmp_path / "input"
    path.write_bytes(b"query")
    store.upload(path, "queries/stale/audio")
    repo.create_job("stale", {"status": "queued", "stage": "queued", "audio_key": "queries/stale/audio",
                              "options": {}, "expires_at": time.time() + 10000})
    old = repo.claim_job("first", lease_seconds=60)
    repo.recover_jobs(time.time() + 61)
    new = repo.claim_job("second", lease_seconds=60)
    assert new["lease_token"] != old["lease_token"]
    with pytest.raises(PermissionError):
        process_job(repo, store, Analyzer(), old)
    assert (store.root / "queries/stale/audio").exists()
    assert repo.get_job("stale")["status"] == "processing"


def test_expired_upload_delete_failure_is_retried_without_blocking_other_jobs(tmp_path):
    class FailingStore(LocalObjectStore):
        fail = True

        def delete(self, key):
            if key == "queries/a/audio" and self.fail:
                raise OSError("object store unavailable")
            super().delete(key)

    store = FailingStore(tmp_path / "objects")
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}", object_store=store)
    repo.init_schema()
    source = tmp_path / "input"
    source.write_bytes(bytes(range(64)))
    for name in ("a", "b"):
        key = f"queries/{name}/audio"
        store.upload(source, key)
        repo.create_job(name, {"status": "queued", "audio_key": key,
                               "options": {}, "expires_at": 1})

    assert expire_jobs(repo, store, now=2) == 1
    assert repo.get_job("a")["cleanup_pending"] is True
    assert (store.root / "queries/a/audio").exists()
    assert repo.get_job("b") is None
    assert not (store.root / "queries/b/audio").exists()
    store.fail = False
    assert expire_jobs(repo, store, now=2) == 1
    assert repo.get_job("a") is None
    assert not (store.root / "queries/a/audio").exists()


def test_expiry_preserves_active_worker_lease(tmp_path):
    store = LocalObjectStore(tmp_path / "objects")
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}", object_store=store)
    repo.init_schema()
    source = tmp_path / "input"
    source.write_bytes(b"transient")
    store.upload(source, "queries/live/audio")
    repo.create_job("live", {"status": "queued", "audio_key": "queries/live/audio",
                             "options": {}, "expires_at": 100.0})
    repo.claim_job("worker", now=90, lease_seconds=30)
    assert expire_jobs(repo, store, now=101) == 0
    assert (store.root / "queries/live/audio").exists()
    assert expire_jobs(repo, store, now=121) == 1
    assert repo.get_job("live") is None
