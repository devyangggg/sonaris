import hashlib
import json
import os
import threading
import time
import wave
from dataclasses import replace

import pytest

from sonaris.catalogue import CatalogRepository
from sonaris.domain import ANALYSIS_VERSION, Analysis, AspectFeature, Permissions, RightsRecord
from sonaris.storage import LocalObjectStore


def make_silent_wav(path):
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\0\0" * 8000)


@pytest.fixture
def setup_catalogue(tmp_path):
    store = LocalObjectStore(tmp_path / "objects")
    url = f"sqlite:///{tmp_path / 'catalogue.db'}"
    repo = CatalogRepository(url, object_store=store)
    repo.init_schema()
    path = tmp_path / "input.bin"
    path.write_bytes(b"synthetic nonmusical data")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    feature = AspectFeature("rhythm", "ready", (0.6, 0.8), {}, "f1")
    analysis = Analysis(digest, 1.0, ANALYSIS_VERSION, {"rhythm": feature})
    rights = RightsRecord("right-a", "source-a", "owner", "license", "evidence", Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True), True)
    return repo, store, path, analysis, rights, url


def register(repo, path, analysis, rights_id="right-a", owner="owner"):
    return repo.register_file(path, rights_id=rights_id, title="Title", artist="Artist", owner_id=owner, analysis=analysis)


def test_manifest_registration_queues_analysis_and_shares_local_root(tmp_path, monkeypatch, capsys):
    from sonaris.cli import main

    root = tmp_path / "configured-objects"
    monkeypatch.setenv("SONARIS_LOCAL_OBJECT_ROOT", str(root))
    url = f"sqlite:///{tmp_path / 'catalogue.db'}"
    rights_path = tmp_path / "rights.json"
    rights_path.write_text(json.dumps({"rights_id": "r", "source_id": "s", "owner_id": "o", "license_identifier": "license", "evidence": "reviewed", "verified": True, "permissions": {"catalogue_storage": True, "catalogue_analysis": True, "recommendation_visibility": True}}))
    main(["--database-url", url, "approve-rights", str(rights_path)])
    source = tmp_path / "original"
    make_silent_wav(source)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([{"path": "original", "rights_id": "r", "owner_id": "o", "title": "Title", "artist": "Artist"}]))
    main(["--database-url", url, "register-manifest", str(manifest)])
    track_id = capsys.readouterr().out.strip()
    main(["--database-url", url, "register-manifest", str(manifest)])
    assert capsys.readouterr().out.strip() == track_id
    restarted = CatalogRepository(url)
    assert restarted.get_track(track_id)["analysis_status"] == "queued"
    assert restarted.list_tracks()[0]["track_id"] == track_id
    assert restarted.list_candidates() == []
    claimed = restarted.claim_analysis_job(now=10)
    assert claimed["track_id"] == track_id
    assert restarted.claim_analysis_job(now=10) is None
    assert (root / "catalog" / hashlib.sha256(source.read_bytes()).hexdigest()).read_bytes() == source.read_bytes()


def test_supplied_analysis_completes_queued_matching_version(setup_catalogue):
    repo, _, path, analysis, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    make_silent_wav(path)
    track_id = repo.register_file(path, rights_id=rights.rights_id, title="T", artist="A", owner_id=rights.owner_id)
    assert repo.get_track(track_id)["analysis_status"] == "queued"
    supplied = replace(analysis, version=ANALYSIS_VERSION, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    assert register(repo, path, supplied) == track_id
    assert repo.get_track(track_id)["analysis_status"] == "ready"
    assert repo.get_candidate(track_id).analysis == supplied
    assert repo.claim_analysis_job() is None


def test_only_active_analysis_and_jobs_are_visible(setup_catalogue):
    repo, _, path, analysis, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    drums = AspectFeature("drums", "ready", (0.6, 0.8), {}, "f1")
    stale = replace(analysis, version="dsp-v1", features={"drums": drums})
    track_id = register(repo, path, stale)

    assert repo.get_candidate(track_id) is None
    assert repo.list_candidates() == []
    assert repo.get_track(track_id)["analysis_status"] == "not_run"
    assert repo.list_tracks()[0]["analysis_status"] == "not_run"

    repo.enqueue_analysis_job("old", track_id, version="dsp-v1")
    assert repo.get_track(track_id)["analysis_status"] == "not_run"
    repo.update_analysis_job("old", {"status": "failed"})
    assert repo.get_track(track_id)["analysis_status"] == "not_run"
    repo.enqueue_analysis_job("active", track_id)
    assert repo.get_track(track_id)["analysis_status"] == "queued"
    active_job = repo.claim_analysis_job(now=10)
    assert active_job["id"] == "active"
    assert repo.get_track(track_id)["analysis_status"] == "processing"
    repo.update_analysis_job("active", {"status": "failed"}, lease_token=active_job["lease_token"], now=11)
    assert repo.get_track(track_id)["analysis_status"] == "failed"
    repo.update_analysis_job("active", {"status": "completed"})
    assert repo.get_track(track_id)["analysis_status"] == "not_run"

    repo.save_analysis(track_id, analysis)
    assert repo.get_track(track_id)["analysis_status"] == "ready"
    assert repo.list_tracks()[0]["analysis_status"] == "ready"
    assert repo.get_candidate(track_id).analysis == analysis
    assert [candidate.analysis for candidate in repo.list_candidates()] == [analysis]
    assert {row["version"] for row in repo._execute("SELECT version FROM analyses WHERE track_id=?", (track_id,)).fetchall()} == {"dsp-v1", ANALYSIS_VERSION}

    repo.approve_rights(replace(rights, verified=False))
    assert repo.get_candidate(track_id) is None
    assert repo.list_candidates() == []
    assert repo.get_track(track_id) is None
    assert repo.list_tracks() == []


def test_deferred_registration_rejects_corrupt_input_before_storage(setup_catalogue):
    repo, store, path, _, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    with pytest.raises(ValueError, match="probe audio"):
        repo.register_file(path, rights_id=rights.rights_id, title="T", artist="A", owner_id=rights.owner_id)
    assert repo.list_tracks() == []
    assert list(store.root.rglob("catalog/*")) == []
    assert repo.claim_analysis_job() is None


def test_requires_verified_independent_permissions_and_matching_owner(setup_catalogue):
    repo, store, path, analysis, rights, _ = setup_catalogue
    with pytest.raises(PermissionError):
        register(repo, path, analysis)
    repo.approve_rights(replace(rights, verified=False))
    with pytest.raises(PermissionError):
        register(repo, path, analysis)
    for key in ("catalogue_storage", "catalogue_analysis", "recommendation_visibility"):
        repo.approve_rights(replace(rights, permissions=replace(rights.permissions, **{key: False})))
        with pytest.raises(PermissionError):
            register(repo, path, analysis)
    repo.approve_rights(rights)
    with pytest.raises(PermissionError):
        register(repo, path, analysis, owner="other")
    with pytest.raises(ValueError):
        register(repo, path, replace(analysis, sha256="wrong"))
    assert repo.list_candidates() == []
    assert list(store.root.rglob("catalog/*")) == []


def test_idempotence_source_rights_persistence_and_shared_delete(setup_catalogue):
    repo, store, path, analysis, rights, url = setup_catalogue
    repo.approve_rights(rights)
    a = register(repo, path, analysis)
    assert register(repo, path, analysis) == a
    second = replace(rights, rights_id="right-b", source_id="source-b", permissions=replace(rights.permissions, model_training=True))
    repo.approve_rights(second)
    b = register(repo, path, analysis, "right-b")
    assert a != b
    restarted = CatalogRepository(url, object_store=store)
    assert restarted.get_candidate(a).analysis == analysis
    assert restarted.get_candidate(a).rights.model_training is False
    assert restarted.get_candidate(b).rights.model_training is True
    changed = replace(analysis, version="dsp-v1")
    restarted.save_analysis(a, changed)
    assert restarted.get_candidate(a).analysis == analysis
    object_path = store.root / "catalog" / analysis.sha256
    assert object_path.read_bytes() == path.read_bytes()
    restarted.delete_track(a)
    assert object_path.exists() and restarted.get_candidate(b) is not None
    restarted.delete_track(b)
    assert not object_path.exists()
    assert restarted.list_candidates() == []


def test_storage_failure_does_not_publish_or_remove_track(setup_catalogue, monkeypatch):
    repo, store, path, analysis, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    original_upload = store.upload
    def fail(*args):
        raise OSError("storage unavailable")
    monkeypatch.setattr(store, "upload", fail)
    with pytest.raises(OSError):
        register(repo, path, analysis)
    assert repo.list_candidates() == []
    monkeypatch.setattr(store, "upload", original_upload)
    track_id = register(repo, path, analysis)
    monkeypatch.setattr(store, "delete", fail)
    with pytest.raises(OSError):
        repo.delete_track(track_id)
    assert repo.get_candidate(track_id) is not None


def test_shared_original_survives_registration_outage_and_first_delete(setup_catalogue, monkeypatch, tmp_path):
    repo, store, path, analysis, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    first = register(repo, path, analysis)
    repo.approve_rights(replace(rights, rights_id="right-b"))

    def unavailable(*args):
        raise OSError("object store unavailable")

    monkeypatch.setattr(store, "upload", unavailable)
    second = register(repo, path, analysis, "right-b")
    monkeypatch.setattr(store, "delete", unavailable)
    repo.delete_track(first)
    downloaded = tmp_path / "downloaded"
    repo.download_track(second, downloaded)
    assert downloaded.read_bytes() == path.read_bytes()
    with pytest.raises(OSError):
        repo.delete_track(second)
    assert repo.get_candidate(second) is not None
    repo.download_track(second, downloaded)
    assert downloaded.read_bytes() == path.read_bytes()


def test_failed_registration_does_not_delete_shared_original(setup_catalogue, monkeypatch, tmp_path):
    repo, _, path, analysis, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    first = register(repo, path, analysis)
    repo.approve_rights(replace(rights, rights_id="right-b"))

    def fail_analysis(*args):
        raise OSError("database write failed")

    monkeypatch.setattr(repo, "_save_analysis", fail_analysis)
    with pytest.raises(OSError, match="database write failed"):
        register(repo, path, analysis, "right-b")
    assert [track["track_id"] for track in repo.list_tracks()] == [first]
    downloaded = tmp_path / "downloaded"
    repo.download_track(first, downloaded)
    assert downloaded.read_bytes() == path.read_bytes()


def test_simultaneous_claims_across_connections(setup_catalogue):
    repo, store, path, analysis, rights, url = setup_catalogue
    repo.approve_rights(rights)
    track = register(repo, path, analysis)
    repo.enqueue_analysis_job("analysis", track)
    repo.create_job("query", {"status": "queued", "expires_at": 1000})
    other = CatalogRepository(url, object_store=store)

    def race(method):
        barrier = threading.Barrier(2)
        results = []
        errors = []

        def claim(connection, name):
            try:
                barrier.wait(timeout=5)
                results.append(getattr(connection, method)(name, now=10))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=claim, args=(connection, name))
                   for connection, name in ((repo, "first"), (other, "second"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        assert not any(thread.is_alive() for thread in threads)
        assert not errors
        assert len(results) == 2
        assert sum(result is not None for result in results) == 1

    race("claim_job")
    race("claim_analysis_job")


def test_enrollment_requires_approved_exact_hash(setup_catalogue):
    repo, _, path, analysis, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    kwargs = {"rights_id": rights.rights_id, "owner_id": rights.owner_id, "title": "T", "artist": "A", "analysis": analysis, "enrollment": True}
    with pytest.raises(PermissionError):
        repo.register_file(path, **kwargs)
    repo.approve_rights(replace(rights, approved_sha256="0" * 64))
    with pytest.raises(PermissionError):
        repo.register_file(path, **kwargs)
    repo.approve_rights(replace(rights, approved_sha256=analysis.sha256))
    assert repo.get_candidate(repo.register_file(path, **kwargs)) is not None


def test_analysis_job_deduplication_and_cancellation_arbitration(setup_catalogue, tmp_path):
    repo, _, path, analysis, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    track_id = register(repo, path, analysis)
    assert repo.enqueue_analysis_job("a1", track_id) == "a1"
    assert repo.enqueue_analysis_job("a2", track_id) == "a1"
    assert repo.claim_analysis_job(now=10, lease_seconds=10)["track_id"] == track_id
    assert repo.recover_analysis_jobs(now=19) == 0
    assert repo.recover_analysis_jobs(now=20) == 1
    download = tmp_path / "download"
    repo.download_track(track_id, download)
    assert download.read_bytes() == path.read_bytes()
    repo.create_job("cancel", {"expires_at": 100, "status": "queued"})
    assert repo.request_cancel("cancel") == "queued"
    assert repo.claim_job(now=1)["cancel_requested"]
    assert not repo.begin_enrollment("cancel")
    assert not repo.complete_job("cancel", {"stage": "cleanup"})
    cancelled = repo.get_job("cancel")
    assert repo.complete_cancelled_job("cancel", {"status": "cancelled", "cleanup_pending": True}, lease_token=cancelled["lease_token"], now=2)
    assert repo.list_cleanup_jobs()[0]["id"] == "cancel"
    repo.update_job("cancel", {"cleanup_pending": False})
    assert repo.list_cleanup_jobs() == []


def test_jobs_are_durable_and_recover_only_expired_leases(setup_catalogue):
    repo, store, _, _, _, url = setup_catalogue
    repo.create_job("j", {"status": "queued", "expires_at": 1000, "key": "queries/j", "owner": "owner"})
    job = repo.claim_job("worker1", now=10, lease_seconds=20)
    assert job["status"] == "processing" and job["lease_until"] == 30
    second = CatalogRepository(url, object_store=store)
    assert second.recover_jobs(now=29) == 0
    assert second.claim_job(now=29) is None
    assert second.recover_jobs(now=30) == 1
    current = second.claim_job("worker2", now=30)
    assert current["lease_owner"] == "worker2"
    with pytest.raises(PermissionError):
        repo.update_job("j", {"status": "complete"}, lease_token=job["lease_token"], now=31)
    with pytest.raises(PermissionError):
        repo.begin_enrollment("j", lease_token=job["lease_token"], now=31)
    second.update_job("j", {"status": "complete", "result": [1], "cleanup_pending": True}, lease_token=current["lease_token"], now=31)
    assert repo.get_job("j")["result"] == [1]
    assert repo.list_expired_jobs(1000)[0]["cleanup_pending"]
    repo.delete_job("j")
    assert second.get_job("j") is None


def test_staging_finalization_rejects_expired_or_already_finalized(setup_catalogue):
    repo, _, _, _, _, _ = setup_catalogue
    repo.create_job("ready", {"status": "staging", "expires_at": 100})
    assert repo.finalize_staging("ready", now=99)
    assert not repo.finalize_staging("ready", now=99)
    repo.create_job("late", {"status": "staging", "expires_at": 100})
    assert not repo.finalize_staging("late", now=100)
    assert repo.expire_job("late", now=100)
    assert not repo.finalize_staging("late", now=99)
    assert not repo.finalize_staging("absent", now=1)


def test_expiry_never_steals_live_lease(setup_catalogue):
    repo, _, _, _, _, _ = setup_catalogue
    repo.create_job("expiring", {"status": "queued", "expires_at": 100})
    lease = repo.claim_job(now=90, lease_seconds=20)
    assert not repo.expire_job("expiring", 100)
    assert repo.expire_job("expiring", 110)
    assert repo.get_job("expiring")["status"] == "expired"
    with pytest.raises(PermissionError):
        repo.update_job("expiring", {"status": "complete"}, lease_token=lease["lease_token"], now=111)
    assert repo.list_cleanup_jobs()[0]["id"] == "expiring"


def test_reconciliation_removes_only_old_unreferenced_objects(setup_catalogue):
    repo, store, path, analysis, rights, _ = setup_catalogue
    repo.approve_rights(rights)
    register(repo, path, analysis)
    orphan = store.root / "catalog" / "orphan"
    orphan.write_bytes(b"interrupted upload")
    active = store.root / "catalog" / analysis.sha256
    recent = store.root / "catalog" / "recent"
    recent.write_bytes(b"recent upload")
    old = time.time() - 100
    os.utime(orphan, (old, old))
    os.utime(active, (old, old))
    result = repo.reconcile_objects(grace_seconds=50)
    assert result == {"deleted": 1, "cursor": None}
    assert not orphan.exists()
    assert active.exists() and recent.exists()


def test_reconciliation_removes_orphaned_query_objects_not_staged_jobs(setup_catalogue):
    repo, store, path, _, _, _ = setup_catalogue
    store.upload(path, "queries/live/audio")
    store.upload(path, "queries/orphan/audio")
    store.upload(path, "queries/recent/audio")
    old = time.time() - 100
    for key in ("queries/live/audio", "queries/orphan/audio"):
        os.utime(store.root / key, (old, old))
    repo.create_job("live", {"status": "staging", "expires_at": time.time() + 100, "audio_key": "queries/live/audio", "lyrics_key": None})
    assert repo.reconcile_query_objects(grace_seconds=50)["deleted"] == 1
    assert (store.root / "queries/live/audio").exists()
    assert not (store.root / "queries/orphan/audio").exists()
    assert (store.root / "queries/recent/audio").exists()


def test_expired_analysis_worker_cannot_write(setup_catalogue, monkeypatch):
    repo, _, path, analysis, rights, _ = setup_catalogue
    monkeypatch.setattr("sonaris.catalogue.time.time", lambda: 1)
    repo.approve_rights(rights)
    track_id = register(repo, path, analysis)
    repo.enqueue_analysis_job("analysis", track_id)
    first = repo.claim_analysis_job(now=10, lease_seconds=10)
    assert repo.recover_analysis_jobs(now=20) == 1
    second = repo.claim_analysis_job(now=20, lease_seconds=10)
    monkeypatch.setattr("sonaris.catalogue.time.time", lambda: 21)
    with pytest.raises(PermissionError):
        repo.save_analysis(track_id, replace(analysis, version="stale"), job_id="analysis", lease_token=first["lease_token"])
    repo.save_analysis(track_id, analysis, job_id="analysis", lease_token=second["lease_token"])
    assert repo.get_candidate(track_id).analysis.version == ANALYSIS_VERSION
