"""Local-only acquisition tests use generated numeric signals, never source music."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from sonaris.acquisition import acquire_batch, main
from sonaris.acquisition_manifest import AcquisitionEntry
from sonaris.analyzer import Analyzer
from sonaris.catalogue import CatalogRepository
from sonaris.domain import Permissions, RightsRecord, SearchOptions
from sonaris.retrieval import rank
from sonaris.storage import LocalObjectStore
from sonaris.worker import run_once


def numeric_audio(path: Path, seed: int, *, format: str = "WAV", seconds: int = 3) -> bytes:
    samples = np.random.default_rng(seed).standard_normal(22050 * seconds).astype("float32") * .1
    sf.write(path, samples, 22050, format=format)
    return path.read_bytes()


@pytest.fixture
def local(tmp_path):
    root = tmp_path / "objects"
    store = LocalObjectStore(root)
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'catalogue.db'}", object_store=store)
    repo.init_schema()
    yield tmp_path, repo, store
    repo.db.close()


def entry(number=1, *, sha256=None):
    return AcquisitionEntry(
        url=f"https://cleared.example/audio/{number}.wav", rights_id=f"right-{number}",
        owner_id="curator", source_id=f"source-{number}",
        license_identifier="reviewed-license", evidence_ref="private-evidence",
        attribution="Artist, source", title=f"Numeric {number}", artist="Synthetic",
        sha256=sha256,
    )


def approve(repo, item, *, digest=None, training=False):
    repo.approve_rights(RightsRecord(
        rights_id=item.rights_id, owner_id=item.owner_id, source_id=item.source_id,
        license_identifier=item.license_identifier, evidence=item.evidence_ref,
        verified=True, approved_sha256=digest,
        permissions=Permissions(catalogue_storage=True, catalogue_analysis=True,
                                recommendation_visibility=True, model_training=training),
    ))


def transfer(data, *, fail=None):
    def fetch(url, path, **kwargs):
        assert url.startswith("https://cleared.example/")
        assert kwargs["allowed_hosts"] == {"cleared.example"}
        if fail == "timeout":
            path.write_bytes(data[:32])
            raise TimeoutError("source unavailable")
        path.write_bytes(data)
        return hashlib.sha256(data).hexdigest(), len(data)
    return fetch


def acquire(local, items, data, **kwargs):
    _, repo, store = local
    return acquire_batch(items, repo, object_root=store.root,
                         allowed_hosts={"cleared.example"}, min_free_bytes=0,
                         transfer=transfer(data), **kwargs)


def test_approved_source_registers_once_and_participates_in_search(local):
    tmp, repo, store = local
    file = tmp / "numeric.wav"
    data = numeric_audio(file, 1)
    item = entry(sha256=hashlib.sha256(data).hexdigest())
    approve(repo, item, training=False)
    first = acquire(local, [item], data)
    second = acquire(local, [item], data)
    assert first == second
    assert len(repo.list_tracks()) == 1
    assert repo.get_track(first[0])["analysis_status"] == "queued"
    assert run_once(repo, store, Analyzer(), "worker")
    assert repo.get_candidate(first[0]) is not None
    other = tmp / "query.wav"
    numeric_audio(other, 2)
    hits = rank(Analyzer().analyze(other), repo.list_candidates(), SearchOptions(aspects=("overall",)))
    assert [hit.track_id for hit in hits] == first
    assert not list((tmp / "acquisition-tmp").rglob("original"))
    assert len(list((store.root / "catalog").iterdir())) == 1


def test_pinned_redownload_restores_missing_analyzed_original(local):
    tmp, repo, store = local
    data = numeric_audio(tmp / "original.wav", 101)
    digest = hashlib.sha256(data).hexdigest()
    item = entry(sha256=digest)
    approve(repo, item, digest=digest)
    track = acquire(local, [item], data)[0]
    assert run_once(repo, store, Analyzer(), "worker")
    before_track = repo.get_track(track)
    before_candidate = repo.get_candidate(track)
    jobs = [tuple(row) for row in repo._execute("SELECT * FROM analysis_jobs").fetchall()]
    assert before_candidate is not None
    assert jobs

    original = store.root / "catalog" / digest
    original.unlink()
    assert acquire(local, [item], data) == [track]

    assert original.read_bytes() == data
    assert repo.get_track(track) == before_track
    assert [record["track_id"] for record in repo.list_tracks()] == [track]
    assert repo.get_candidate(track) == before_candidate
    assert [tuple(row) for row in repo._execute("SELECT * FROM analysis_jobs").fetchall()] == jobs
    query = tmp / "query.wav"
    numeric_audio(query, 102)
    hits = rank(Analyzer().analyze(query), repo.list_candidates(), SearchOptions(aspects=("overall",)))
    assert [hit.track_id for hit in hits] == [track]
    assert not list((tmp / "acquisition-tmp").rglob("original"))


def test_pinned_redownload_rejects_changed_bytes_without_republishing(local):
    tmp, repo, store = local
    data = numeric_audio(tmp / "original.wav", 103)
    digest = hashlib.sha256(data).hexdigest()
    item = entry(sha256=digest)
    approve(repo, item, digest=digest)
    track = acquire(local, [item], data)[0]
    original = store.root / "catalog" / digest
    original.unlink()
    changed = numeric_audio(tmp / "changed.wav", 104)

    with pytest.raises(ValueError, match="SHA-256"):
        acquire(local, [item], changed)

    assert not original.exists()
    assert not (store.root / "catalog" / hashlib.sha256(changed).hexdigest()).exists()
    assert [record["track_id"] for record in repo.list_tracks()] == [track]
    assert not list((tmp / "acquisition-tmp").rglob("original"))


@pytest.mark.parametrize("failure", ["quota", "free_space", "revoked", "revoked_during_transfer"])
def test_missing_original_restore_respects_limits_and_rights(local, failure):
    tmp, repo, store = local
    data = numeric_audio(tmp / "original.wav", 105)
    digest = hashlib.sha256(data).hexdigest()
    item = entry(sha256=digest)
    approve(repo, item, digest=digest)
    track = acquire(local, [item], data)[0]
    original = store.root / "catalog" / digest
    original.unlink()

    kwargs = {}
    fetch = transfer(data)
    if failure == "quota":
        kwargs["max_catalogue_bytes"] = len(data) - 1
    elif failure == "free_space":
        kwargs.update(min_free_bytes=4, free_bytes=lambda path: len(data) + 3)
    elif failure == "revoked":
        repo.approve_rights(replace(repo.get_rights(item.rights_id), verified=False))
        def fetch(*args, **kwargs):
            raise AssertionError("Revoked rights must be rejected before download")
    else:
        def fetch(url, path, **kwargs):
            repo.approve_rights(replace(repo.get_rights(item.rights_id), verified=False))
            return transfer(data)(url, path, **kwargs)

    kwargs.setdefault("min_free_bytes", 0)
    with pytest.raises(PermissionError if failure.startswith("revoked") else ValueError):
        acquire_batch([item], repo, object_root=store.root,
                      allowed_hosts={"cleared.example"}, transfer=fetch, **kwargs)

    assert not original.exists()
    assert [row[0] for row in repo._execute("SELECT track_id FROM tracks").fetchall()] == [track]
    assert not list((tmp / "acquisition-tmp").rglob("original"))


def test_shared_bytes_keep_distinct_rights_and_one_original(local):
    tmp, repo, store = local
    file = tmp / "numeric.flac"
    data = numeric_audio(file, 3, format="FLAC")
    items = [entry(1), entry(2)]
    for item in items:
        approve(repo, item)
    tracks = acquire(local, items, data)
    assert len(set(tracks)) == 2
    assert len(repo.list_tracks()) == 2
    assert len(list((store.root / "catalog").iterdir())) == 1


def test_rights_changed_before_download_fails_without_network(local):
    _, repo, store = local
    item = entry()
    approve(repo, item)
    changed = AcquisitionEntry(**{**vars(item), "license_identifier": "changed-license"})
    def forbidden(*args, **kwargs):
        raise AssertionError("No network request is allowed")
    with pytest.raises(PermissionError):
        acquire_batch([changed], repo, object_root=store.root,
                      allowed_hosts={"cleared.example"}, min_free_bytes=0, transfer=forbidden)
    assert not repo.list_tracks()


@pytest.mark.parametrize("kind", ["manifest_hash", "rights_hash", "corrupt", "unsupported", "too_long"])
def test_rejected_media_never_publishes(local, kind):
    tmp, repo, store = local
    file = tmp / "input"
    if kind == "corrupt":
        data = b"not an audio file"
    else:
        data = numeric_audio(file, 4, format="WAV" if kind != "unsupported" else "AIFF")
    item = entry(sha256="0" * 64 if kind == "manifest_hash" else None)
    approve(repo, item, digest="0" * 64 if kind == "rights_hash" else None)
    with pytest.raises((PermissionError, ValueError)):
        acquire_batch([item], repo, object_root=store.root,
                      allowed_hosts={"cleared.example"}, min_free_bytes=0,
                      max_duration_seconds=2 if kind == "too_long" else 900,
                      transfer=transfer(data))
    assert not repo.list_tracks()
    assert not list((store.root / "catalog").glob("*"))
    assert not list((tmp / "acquisition-tmp").rglob("original"))


def test_rights_revoked_while_transferring_cannot_enter_catalogue(local):
    tmp, repo, store = local
    item = entry()
    approve(repo, item)
    data = numeric_audio(tmp / "input", 7)

    def revoke_then_fetch(url, path, **kwargs):
        rights = repo.get_rights(item.rights_id)
        repo.approve_rights(replace(rights, verified=False))
        return transfer(data)(url, path, **kwargs)

    with pytest.raises(PermissionError):
        acquire_batch([item], repo, object_root=store.root,
                      allowed_hosts={"cleared.example"}, min_free_bytes=0,
                      transfer=revoke_then_fetch)
    assert not repo.list_tracks()
    assert not list((tmp / "acquisition-tmp").rglob("original"))


def test_quota_and_free_space_fail_without_removing_existing_asset(local):
    tmp, repo, store = local
    file = tmp / "input"
    data = numeric_audio(file, 5)
    first, second = entry(1), entry(2)
    for item in (first, second):
        approve(repo, item)
    track = acquire_batch([first], repo, object_root=store.root,
                          allowed_hosts={"cleared.example"}, min_free_bytes=0,
                          max_catalogue_bytes=len(data), transfer=transfer(data))[0]
    with pytest.raises(ValueError, match="quota"):
        acquire_batch([second], repo, object_root=store.root,
                      allowed_hosts={"cleared.example"}, min_free_bytes=0,
                      max_catalogue_bytes=len(data), transfer=transfer(data))
    with pytest.raises(ValueError, match="space"):
        acquire_batch([second], repo, object_root=store.root,
                      allowed_hosts={"cleared.example"}, min_free_bytes=4,
                      max_catalogue_bytes=2 * len(data),
                      free_bytes=lambda path: len(data) + 3, transfer=transfer(data))
    assert [record["track_id"] for record in repo.list_tracks()] == [track]
    retrieved = tmp / "retrieved"
    repo.download_track(track, retrieved)
    assert retrieved.read_bytes() == data


def test_failed_catalogue_upload_keeps_existing_record_and_cleans_staging(local, monkeypatch):
    tmp, repo, store = local
    first, second = entry(1), entry(2)
    approve(repo, first)
    approve(repo, second)
    old_bytes = numeric_audio(tmp / "old.wav", 9)
    old_id = acquire(local, [first], old_bytes)[0]
    new_bytes = numeric_audio(tmp / "new.wav", 10)
    original_upload = store.upload

    def unavailable(path, key):
        if key.startswith("catalog/") and key != f"catalog/{hashlib.sha256(old_bytes).hexdigest()}":
            raise OSError("catalogue object store unavailable")
        return original_upload(path, key)

    monkeypatch.setattr(store, "upload", unavailable)
    with pytest.raises(OSError, match="unavailable"):
        acquire(local, [second], new_bytes)
    assert [item["track_id"] for item in repo.list_tracks()] == [old_id]
    retrieved = tmp / "retrieved"
    repo.download_track(old_id, retrieved)
    assert retrieved.read_bytes() == old_bytes
    assert not list((tmp / "acquisition-tmp").rglob("original"))


def test_timeout_partial_and_dead_process_staging_cleanup(local, monkeypatch):
    tmp, repo, store = local
    item = entry()
    approve(repo, item)
    data = numeric_audio(tmp / "input", 6)
    with pytest.raises(TimeoutError):
        acquire_batch([item], repo, object_root=store.root,
                      allowed_hosts={"cleared.example"}, min_free_bytes=0,
                      transfer=transfer(data, fail="timeout"))
    staging = tmp / "acquisition-tmp"
    assert not list(staging.rglob("original"))
    dead = staging / "job-99999999-abandoned"
    dead.mkdir()
    (dead / "original").write_bytes(data)
    unrelated = staging / "unrelated"
    unrelated.mkdir()
    def dead_process(pid, signal):
        raise ProcessLookupError()

    monkeypatch.setattr("sonaris.acquisition.os.kill", dead_process)
    assert acquire(local, [item], data)
    assert not dead.exists()
    assert unrelated.exists()
    assert len(repo.list_tracks()) == 1


def test_cli_registers_locally_without_network_in_tests(local, monkeypatch, capsys):
    tmp, repo, store = local
    data = numeric_audio(tmp / "input", 8)
    item = entry()
    approve(repo, item)
    manifest = tmp / "approved.json"
    manifest.write_text(json.dumps([{key: value for key, value in vars(item).items()
                                     if value is not None}]))
    monkeypatch.setattr("sonaris.acquisition.download", transfer(data))
    assert main([str(manifest), "--database-url", repo.database_url,
                 "--object-root", str(store.root), "--allow-host", "cleared.example",
                 "--min-free-bytes", "0"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["registered_sources"] == {"source-1": 1}
    assert report["catalogue_bytes"] == len(data)
    assert report["staging_bytes"] == 0
    assert report["free_bytes"] > 0
    assert len(report["registered_tracks"]) == 1


def test_cli_rejects_absent_database_without_creating_files(tmp_path):
    database = tmp_path / "missing.db"
    with pytest.raises(ValueError, match="existing local SQLite"):
        main([str(tmp_path / "manifest.json"), "--database-url", f"sqlite:///{database}",
              "--allow-host", "cleared.example"])
    assert not database.exists()
