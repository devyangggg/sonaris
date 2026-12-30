import hashlib
import io
import json
import threading

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from sonaris.analyzer import Analyzer
from sonaris.api import create_app
from sonaris.catalogue import CatalogRepository
from sonaris.config import Settings
from sonaris.domain import ANALYSIS_VERSION, Permissions, RightsRecord
from sonaris.fingerprint import same_recording
from sonaris.storage import LocalObjectStore
from sonaris.query import expire_jobs
from sonaris.worker import run_once


def audio_bytes(seed):
    rng = np.random.default_rng(seed)
    samples = (rng.standard_normal(44100) * 0.12).astype("float32")
    output = io.BytesIO()
    sf.write(output, samples, 22050, format="WAV")
    return output.getvalue()


@pytest.fixture
def setup(tmp_path):
    store = LocalObjectStore(tmp_path / "objects")
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}", object_store=store)
    repo.init_schema()
    settings = Settings(max_upload_bytes=200000, job_ttl_seconds=3600)
    client = TestClient(create_app(repo, store, settings, local_only=False))
    return tmp_path, repo, store, client


def rights(record_id, owner, digest=None, verified=True):
    return RightsRecord(rights_id=record_id, source_id=record_id, owner_id=owner,
                        license_identifier="test", evidence="local test approval", verified=verified,
                        approved_sha256=digest,
                        permissions=Permissions(catalogue_storage=True, catalogue_analysis=True,
                                                recommendation_visibility=True))


def submit(client, data, enrollment=None):
    options = {"aspects": ["overall"]}
    if enrollment is not None:
        options["catalogue_enrollment"] = enrollment
    return client.post("/v1/search/jobs", data={"options": json.dumps(options)},
                       files={"audio": ("noise.wav", data, "audio/wav")})


def test_upload_rank_then_promote_and_purge(setup):
    root, repo, store, client = setup
    analyzer = Analyzer()
    for i in range(6):
        path = root / f"{i}.wav"
        path.write_bytes(audio_bytes(i))
        repo.approve_rights(rights(f"catalog-{i}", "owner"))
        repo.register_file(path, rights_id=f"catalog-{i}", title=f"Noise {i}",
                           artist="Synthetic", owner_id="owner", analysis=analyzer.analyze(path))
    data = audio_bytes(20)
    digest = hashlib.sha256(data).hexdigest()
    repo.approve_rights(rights("contribution", "uploader", digest))
    response = submit(client, data, {"requested": True, "approved_rights_record_id": "contribution",
                                     "owner_id": "uploader", "title": "Upload", "artist": "Synthetic"})
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert client.get(f"/v1/search/jobs/{job_id}").json()["status"] == "queued"
    assert run_once(repo, store, analyzer, "test-worker")
    job = client.get(f"/v1/search/jobs/{job_id}").json()
    assert job["status"] == "completed"
    assert len(job["results"]) == 5
    assert [hit["score"] for hit in job["results"]] == sorted(
        (hit["score"] for hit in job["results"]), reverse=True
    )
    assert len({hit["track_id"] for hit in job["results"]}) == 5
    assert all(0 <= hit["coverage"] <= 1 for hit in job["results"])
    assert job["enrollment"]["status"] == "enrolled"
    assert len(repo.list_candidates()) == 7
    assert job["enrollment"]["track_id"] not in {hit["track_id"] for hit in job["results"]}
    assert job["enrollment"]["training_permitted"] is False
    assert not list((store.root / "queries").rglob("audio"))
    assert "audio_key" not in job


def test_indexed_search_deduplicates_recordings_and_backfills(setup):
    root, repo, _, client = setup
    analyzer = Analyzer()
    rng = np.random.default_rng(849)
    sample_rate = 22050
    sample_count = sample_rate * 4
    seed = rng.normal(0, .1, sample_count).astype("float32")
    recording = rng.normal(0, .1, sample_count).astype("float32")
    times = np.arange(sample_count) / sample_rate
    other_recordings = [
        (.3 * np.sin(2 * np.pi * frequency * times)
         + rng.normal(0, .01, sample_count)).astype("float32")
        for frequency in (220, 440, 880, 1760)
    ]
    sources = [(seed, "PCM_16"), (recording, "PCM_16"), (recording, "PCM_24")]
    sources.extend((samples, "PCM_16") for samples in other_recordings)

    track_ids, analyses, digests = [], [], []
    for index, (samples, subtype) in enumerate(sources):
        path = root / f"recording-{index}.wav"
        sf.write(path, samples, sample_rate, subtype=subtype)
        digests.append(hashlib.sha256(path.read_bytes()).hexdigest())
        analysis = analyzer.analyze(path)
        analyses.append(analysis)
        repo.approve_rights(rights(f"recording-rights-{index}", "owner"))
        track_ids.append(repo.register_file(
            path, rights_id=f"recording-rights-{index}", title=f"Numeric {index}",
            artist="Synthetic", owner_id="owner", analysis=analysis,
        ))

    assert digests[1] != digests[2]
    fingerprints = [analysis.recording_fingerprint for analysis in analyses]
    assert all(fingerprints)
    assert same_recording(fingerprints[1], fingerprints[2])
    assert all(
        not same_recording(fingerprints[i], fingerprints[j])
        for i in range(len(fingerprints)) for j in range(i)
        if (j, i) != (1, 2)
    )

    # Score candidates separately through the API to determine the expected order.
    individually_scored = []
    for track_id in track_ids[1:]:
        response = client.post("/v1/search", json={
            "track_id": track_ids[0], "aspects": ["overall"],
            "filters": {"track_id": track_id},
        })
        assert response.status_code == 200
        results = response.json()["results"]
        assert len(results) == 1
        individually_scored.append(results[0])
    ordered = sorted(individually_scored, key=lambda hit: (-hit["score"], hit["track_id"]))
    duplicate_ids = set(track_ids[1:3])
    # Both copies would otherwise appear in the un-deduplicated top five.
    assert sum(hit["track_id"] in duplicate_ids for hit in ordered[:5]) == 2
    representative = next(hit["track_id"] for hit in ordered if hit["track_id"] in duplicate_ids)
    expected = [
        hit["track_id"] for hit in ordered
        if hit["track_id"] not in duplicate_ids or hit["track_id"] == representative
    ]

    response = client.post("/v1/search", json={"track_id": track_ids[0], "aspects": ["overall"]})
    assert response.status_code == 200
    results = response.json()["results"]
    result_ids = [hit["track_id"] for hit in results]
    assert len(result_ids) == 5
    assert result_ids == expected
    assert len(set(result_ids)) == 5
    assert track_ids[0] not in result_ids
    assert set(result_ids) & duplicate_ids == {representative}
    assert [hit["score"] for hit in results] == sorted(
        (hit["score"] for hit in results), reverse=True
    )


def test_excerpt_upload_excludes_full_recording_and_cleans_up(setup, monkeypatch):
    root, repo, store, client = setup
    analyzer = Analyzer()
    searches = []
    search = repo.search

    def observed_search(reference, options, **kwargs):
        searches.append(kwargs)
        return search(reference, options, **kwargs)

    monkeypatch.setattr(repo, "search", observed_search)
    rng = np.random.default_rng(83)
    original = (rng.normal(0, .1, 22050 * 7)).astype("float32")
    track_ids = []
    for index, samples in enumerate((original, rng.normal(0, .1, 22050 * 7))):
        path = root / f"excerpt-test-{index}.wav"
        sf.write(path, samples, 22050, subtype="PCM_16")
        repo.approve_rights(rights(f"excerpt-rights-{index}", "owner"))
        track_ids.append(repo.register_file(
            path, rights_id=f"excerpt-rights-{index}", title="Numeric",
            artist="Synthetic", owner_id="owner", analysis=analyzer.analyze(path),
        ))
    indexed = client.post("/v1/search", json={"track_id": track_ids[0], "aspects": ["overall"]})
    assert indexed.status_code == 200
    assert [hit["track_id"] for hit in indexed.json()["results"]] == [track_ids[1]]
    excerpt = io.BytesIO()
    sf.write(excerpt, original[20480:20480 + 22050 * 4], 22050, format="WAV", subtype="PCM_16")
    response = submit(client, excerpt.getvalue())
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert run_once(repo, store, analyzer, "test-worker")
    job = client.get(f"/v1/search/jobs/{job_id}").json()
    assert job["status"] == "completed"
    assert [hit["track_id"] for hit in job["results"]] == [track_ids[1]]
    assert len(searches) == 2
    assert searches[0]["exclude_track_id"] == track_ids[0]
    assert "exclude_sha256" in searches[1]
    assert not list((store.root / "queries").rglob("audio"))


def test_drum_only_rejects_unmeasured_reference_without_hiding_other_aspects(setup):
    root, repo, _, client = setup
    analyzer = Analyzer()
    track_ids = []
    for index in range(2):
        path = root / f"percussive-{index}.wav"
        path.write_bytes(audio_bytes(index))
        repo.approve_rights(rights(f"reviewed-{index}", "owner"))
        track_ids.append(repo.register_file(
            path, rights_id=f"reviewed-{index}", title=f"Numeric {index}",
            artist="Synthetic", owner_id="owner", analysis=analyzer.analyze(path),
        ))

    denied = client.post("/v1/search", json={"track_id": track_ids[0], "aspects": ["drums"]})
    assert denied.status_code == 422
    assert denied.json()["error"]["code"] == "invalid_query"
    assert "Reference has no available selected aspect" in denied.json()["error"]["message"]
    assert "drums: no local separator configured" in denied.json()["error"]["message"]
    usable = client.post("/v1/search", json={
        "track_id": track_ids[0], "aspects": ["drums", "overall"],
    })
    assert usable.status_code == 200
    assert [item["track_id"] for item in usable.json()["results"]] == [track_ids[1]]
    assert usable.json()["results"][0]["aspects"].keys() == {"overall"}


def test_uploaded_drum_only_query_reports_unavailable_and_purges_audio(setup):
    _, repo, store, client = setup
    response = client.post(
        "/v1/search/jobs",
        data={"options": json.dumps({"aspects": ["drums"]})},
        files={"audio": ("numeric.wav", audio_bytes(44), "audio/wav")},
    )
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert run_once(repo, store, Analyzer(), "worker")
    job = client.get(f"/v1/search/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert job["error"]["code"] == "no_comparable_aspects"
    assert "Reference has no available selected aspect" in job["error"]["message"]
    assert "drums: no local separator configured" in job["error"]["message"]
    assert not list((store.root / "queries").rglob("audio"))


def test_denied_and_invalid_audio_cleanup(setup):
    _, repo, store, client = setup
    repo.approve_rights(rights("rights", "actual-owner", hashlib.sha256(audio_bytes(30)).hexdigest()))
    response = submit(client, audio_bytes(30), {"requested": True, "approved_rights_record_id": "rights",
                                               "owner_id": "other"})
    job_id = response.json()["job_id"]
    run_once(repo, store, Analyzer(), "worker")
    result = client.get(f"/v1/search/jobs/{job_id}").json()
    assert result["status"] == "completed"
    assert result["results"] == []
    assert result["enrollment"]["status"] == "denied"
    assert repo.list_tracks() == []
    response = submit(client, b"not audio")
    job_id = response.json()["job_id"]
    run_once(repo, store, Analyzer(), "worker")
    assert client.get(f"/v1/search/jobs/{job_id}").json()["status"] == "failed"
    assert not list((store.root / "queries").rglob("audio"))


def test_pending_track_is_visible_and_can_be_analyzed(setup):
    root, repo, store, client = setup
    path = root / "pending.wav"
    path.write_bytes(audio_bytes(72))
    repo.approve_rights(rights("pending", "owner"))
    track_id = repo.register_file(path, rights_id="pending", title="Pending", artist="Synthetic",
                                  owner_id="owner")
    listing = client.get("/v1/tracks").json()["tracks"]
    assert any(t["track_id"] == track_id and t["analysis_status"] == "queued" for t in listing)
    detail = client.get(f"/v1/tracks/{track_id}").json()
    assert detail["analysis_status"] == "queued"
    assert detail["available_aspects"] == []
    unavailable = client.get(f"/v1/tracks/{track_id}/analysis")
    assert unavailable.status_code == 409
    assert unavailable.json()["error"]["code"] == "analysis_unavailable"
    first = client.post("/v1/analysis/jobs", json={"track_id": track_id})
    assert first.status_code == 202
    assert run_once(repo, store, Analyzer(), "worker")
    assert client.get(f"/v1/tracks/{track_id}").json()["analysis_status"] == "ready"
    assert client.get(f"/v1/tracks/{track_id}/analysis").status_code == 200


def test_capabilities_describe_optional_separator(setup):
    _, _, _, client = setup
    capabilities = client.get("/v1/capabilities").json()
    assert capabilities["analysis_version"] == ANALYSIS_VERSION
    assert any("optional configured Demucs separator" in item
               for item in capabilities["limitations"])


def test_unselected_weight_validation(setup):
    _, _, _, client = setup
    options = json.dumps({"aspects": ["rhythm"], "weights": {"rhythm": 1, "vocals": 1}})
    response = client.post("/v1/search/jobs", data={"options": options},
                           files={"audio": ("noise.wav", audio_bytes(73), "audio/wav")})
    assert response.status_code == 422


def test_missing_requested_vocals_returns_clear_error_and_purges_upload(setup):
    _, repo, store, client = setup
    response = client.post(
        "/v1/search/jobs",
        data={"options": json.dumps({"aspects": ["vocals"]})},
        files={"audio": ("noise.wav", audio_bytes(51), "audio/wav")},
    )
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert run_once(repo, store, Analyzer(), "worker")
    result = client.get(f"/v1/search/jobs/{job_id}").json()
    assert result["status"] == "failed"
    assert result["error"]["code"] == "no_comparable_aspects"
    assert not list((store.root / "queries").rglob("audio"))


def test_http_cancellation_and_analysis_job(setup):
    root, repo, store, client = setup
    analyzer = Analyzer()
    path = root / "original.wav"
    path.write_bytes(audio_bytes(42))
    repo.approve_rights(rights("original", "owner"))
    track = repo.register_file(path, rights_id="original", title="Noise", artist="Synthetic",
                               owner_id="owner", analysis=analyzer.analyze(path))
    response = client.post("/v1/analysis/jobs", json={"track_id": track})
    assert response.status_code == 202
    analysis_job = response.json()["job_id"]
    again = client.post("/v1/analysis/jobs", json={"track_id": track})
    assert again.json()["job_id"] == analysis_job
    assert run_once(repo, store, analyzer, "worker")
    assert client.get(f"/v1/analysis/jobs/{analysis_job}").json()["status"] == "completed"

    job = submit(client, audio_bytes(43)).json()["job_id"]
    assert client.delete(f"/v1/search/jobs/{job}").status_code == 202
    assert run_once(repo, store, analyzer, "worker")
    assert client.get(f"/v1/search/jobs/{job}").json()["status"] == "cancelled"
    assert client.delete(f"/v1/search/jobs/{job}").status_code == 409
    assert not list((store.root / "queries").rglob("audio"))


def test_staging_expiry_cannot_enqueue_late_upload(tmp_path):
    entered, release = threading.Event(), threading.Event()

    class BlockingStore(LocalObjectStore):
        def upload(self, path, key):
            if key.startswith("queries/"):
                entered.set()
                assert release.wait(5)
            super().upload(path, key)

    store = BlockingStore(tmp_path / "objects")
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}", object_store=store)
    repo.init_schema()
    client = TestClient(create_app(repo, store, Settings(job_ttl_seconds=1), local_only=False))
    responses = []
    uploader = threading.Thread(target=lambda: responses.append(submit(client, audio_bytes(55))))
    uploader.start()
    try:
        assert entered.wait(5)
        import time
        assert expire_jobs(repo, store, time.time() + 10) == 1
    finally:
        release.set()
        uploader.join(5)
    assert not uploader.is_alive()
    assert responses[0].status_code == 410
    assert not list((store.root / "queries").rglob("audio"))


def test_running_job_progress_and_cancellation(setup):
    _, repo, store, client = setup
    entered, release = threading.Event(), threading.Event()

    class BlockingAnalyzer:
        def analyze(self, path, *, lyrics=None):
            entered.set()
            assert release.wait(5)
            return Analyzer().analyze(path, lyrics=lyrics)

    job = submit(client, audio_bytes(50)).json()["job_id"]
    worker = threading.Thread(target=run_once, args=(repo, store, BlockingAnalyzer(), "worker"))
    worker.start()
    try:
        assert entered.wait(5)
        progress = client.get(f"/v1/search/jobs/{job}").json()
        assert progress["status"] == "processing"
        assert progress["stage"] == "analyzing"
        assert progress["progress"] == 0.2
        assert client.delete(f"/v1/search/jobs/{job}").status_code == 202
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert client.get(f"/v1/search/jobs/{job}").json()["status"] == "cancelled"
    assert not list((store.root / "queries").rglob("audio"))


def test_enrollment_storage_outage_preserves_existing_original(setup, monkeypatch):
    root, repo, store, client = setup
    analyzer = Analyzer()
    existing = root / "existing.wav"
    existing.write_bytes(audio_bytes(80))
    repo.approve_rights(rights("existing", "owner"))
    track = repo.register_file(existing, rights_id="existing", title="Existing", artist="Synthetic",
                               owner_id="owner", analysis=analyzer.analyze(existing))
    data = audio_bytes(81)
    repo.approve_rights(rights("enrollment", "owner", hashlib.sha256(data).hexdigest()))
    job = submit(client, data, {"requested": True, "approved_rights_record_id": "enrollment",
                                "owner_id": "owner"}).json()["job_id"]
    upload = store.upload

    def unavailable(path, key):
        if key.startswith("catalog/"):
            raise OSError("object store unavailable")
        upload(path, key)

    monkeypatch.setattr(store, "upload", unavailable)
    assert run_once(repo, store, analyzer, "worker")
    result = client.get(f"/v1/search/jobs/{job}").json()
    assert result["status"] == "completed"
    assert result["enrollment"]["status"] == "failed"
    assert [item["track_id"] for item in repo.list_tracks()] == [track]
    downloaded = root / "downloaded"
    repo.download_track(track, downloaded)
    assert downloaded.read_bytes() == existing.read_bytes()
    assert not list((store.root / "queries").rglob("audio"))


def test_cancellation_after_enrollment_starts_cannot_undo_enrollment(setup, monkeypatch):
    _, repo, store, client = setup
    data = audio_bytes(82)
    repo.approve_rights(rights("enrollment", "owner", hashlib.sha256(data).hexdigest()))
    job = submit(client, data, {"requested": True, "approved_rights_record_id": "enrollment",
                                "owner_id": "owner"}).json()["job_id"]
    entered, release = threading.Event(), threading.Event()
    begin = repo.begin_enrollment

    def blocking_begin(*args, **kwargs):
        accepted = begin(*args, **kwargs)
        entered.set()
        assert release.wait(5)
        return accepted

    monkeypatch.setattr(repo, "begin_enrollment", blocking_begin)
    worker = threading.Thread(target=run_once, args=(repo, store, Analyzer(), "worker"))
    worker.start()
    try:
        assert entered.wait(10)
        assert client.delete(f"/v1/search/jobs/{job}").status_code == 409
    finally:
        release.set()
        worker.join(10)
    assert not worker.is_alive()
    result = client.get(f"/v1/search/jobs/{job}").json()
    assert result["enrollment"]["status"] == "enrolled"
    assert client.delete(f"/v1/search/jobs/{job}").status_code == 409
    assert repo.get_track(result["enrollment"]["track_id"]) is not None


def test_worker_death_retries_expired_lease_to_completion(setup):
    _, repo, store, client = setup
    job_id = submit(client, audio_bytes(83)).json()["job_id"]
    import time
    now = time.time()
    dead = repo.claim_job("dead-worker", now=now - 20, lease_seconds=10)
    assert dead["job_id"] == job_id
    assert run_once(repo, store, Analyzer(), "replacement")
    result = client.get(f"/v1/search/jobs/{job_id}").json()
    assert result["status"] == "completed"
    assert result["enrollment"]["status"] == "not_requested"
    assert not list((store.root / "queries").rglob("audio"))
    with pytest.raises(PermissionError):
        repo.update_job(job_id, {"status": "failed"}, lease_token=dead["lease_token"])


def test_approved_record_does_not_authorize_different_bytes(setup):
    _, repo, store, client = setup
    repo.approve_rights(rights("rights", "owner", hashlib.sha256(audio_bytes(45)).hexdigest()))
    job = submit(client, audio_bytes(46), {"requested": True, "approved_rights_record_id": "rights",
                                          "owner_id": "owner"}).json()["job_id"]
    assert run_once(repo, store, Analyzer(), "worker")
    result = client.get(f"/v1/search/jobs/{job}").json()
    assert result["status"] == "completed"
    assert result["enrollment"]["status"] == "denied"
    assert repo.list_tracks() == []


def test_bounds_and_remote_access(setup):
    _, repo, store, client = setup
    assert submit(client, b"x" * 200001).status_code == 413
    body = (b'--boundary\r\nContent-Disposition: form-data; name="audio"; filename="x.wav"\r\n'
            b"Content-Type: audio/wav\r\n\r\n" + b"x" * 800000 + b"\r\n--boundary--\r\n")
    response = client.post("/v1/search/jobs", content=(body[i:i + 8192] for i in range(0, len(body), 8192)),
                           headers={"Content-Type": "multipart/form-data; boundary=boundary"})
    assert response.status_code == 413
    assert not list((store.root / "queries").rglob("audio"))
    local_only = TestClient(create_app(repo, store, Settings(), local_only=True))
    assert local_only.get("/health").status_code == 403
