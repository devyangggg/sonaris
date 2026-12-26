import hashlib
import json
from dataclasses import asdict, replace

import pytest

from sonaris.benchmark import main, run_benchmark
from sonaris.calibration import Calibrator
from sonaris.catalogue import CatalogRepository
from sonaris.domain import ANALYSIS_VERSION, ASPECTS, Analysis, AspectFeature, Permissions, RightsRecord
from sonaris.evaluation import Judgment, Manifest, ManifestItem


@pytest.fixture
def setup_catalogue(tmp_path):
    database = tmp_path / "catalog.sqlite"
    url = f"sqlite:///{database}"
    repo = CatalogRepository(url)
    repo.init_schema()
    permissions = Permissions(catalogue_storage=True, catalogue_analysis=True,
                              recommendation_visibility=True)
    items = []
    overall = [(1, 0), (1, 0), (0, 1)]
    rhythm = [(1, 0), (-1, 0), (1, 0)]
    for i in range(3):
        path = tmp_path / f"input-{i}"
        path.write_bytes(f"numeric fixture {i}".encode())
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        rights = RightsRecord(f"rights-{i}", "source", "owner", "license", "evidence",
                              permissions, True)
        repo.approve_rights(rights)
        features = {a: AspectFeature(a, "ready", vector, {}, "v1")
                    for a, vector in (("overall", overall[i]), ("rhythm", rhythm[i]))}
        analysis = Analysis(digest, 1, ANALYSIS_VERSION, features)
        track = repo.register_file(path, rights_id=rights.rights_id, title=str(i), artist=str(i),
                                   owner_id="owner", analysis=analysis)
        items.append(ManifestItem(track, f"recording-{i}", f"artist-{i}", digest,
                                  permissions, True, "test"))
    manifest = Manifest("sonaris-manifest-v1", "seed", tuple(items))
    judgments = [Judgment(items[0].track_id, items[2].track_id, "rhythm", 1),
                 Judgment(items[0].track_id, items[1].track_id, "rhythm", 0),
                 Judgment(items[0].track_id, items[2].track_id, "bass", 1),
                 Judgment(items[0].track_id, items[2].track_id, "overall", 1)]
    yield repo, url, manifest, judgments
    repo.db.close()


def test_dsp_rankings_coverage_and_reproducibility(setup_catalogue):
    repo, _, manifest, judgments = setup_catalogue
    first = run_benchmark(manifest, judgments, repo)
    second = run_benchmark(manifest, judgments, repo)
    q, a, b = (item.track_id for item in manifest.items)
    assert first["baselines"]["B0"]["rankings"]["rhythm"][q] == [a, b]
    assert first["baselines"]["B2"]["rankings"]["rhythm"][q] == [b, a]
    assert first["baselines"]["B0"]["rankings"]["overall"][q] == [a, b]
    assert first["baselines"]["B2"]["rankings"]["overall"][q] == [b, a]
    assert first["baselines"]["B2"]["rankings"] == second["baselines"]["B2"]["rankings"]
    assert first["baselines"]["B1"]["status"] == "unavailable"
    b2 = first["baselines"]["B2"]
    assert b2["coverage"]["bass"] == {"eligible": 3, "available": 0, "missing": 3,
                                      "queries": 1, "judgments": 1}
    assert b2["metrics"]["bass"]["failures"] == [q]
    assert set(b2["latencies"]) == {"retrieval"}


def test_frozen_mix_and_invalid_vectors(setup_catalogue):
    repo, _, manifest, judgments = setup_catalogue
    items = manifest.items
    mix = {"model": "external", "version": "frozen-v1", "license": "example",
           "vectors": {item.track_id: {"sha256": item.sha256, "vector": vector}
                       for item, vector in zip(items, ([1, 0], [0, 1], [1, 0]))}}
    report = run_benchmark(manifest, judgments, repo, mix_vectors=mix)
    assert report["mix_model"]["model"] == "external"
    assert report["baselines"]["B1"]["rankings"]["rhythm"][items[0].track_id][0] == items[2].track_id
    incomplete = {**mix, "vectors": {items[0].track_id: mix["vectors"][items[0].track_id]}}
    with pytest.raises(ValueError, match="cover every"):
        run_benchmark(manifest, judgments, repo, mix_vectors=incomplete)
    mix["vectors"][items[1].track_id]["vector"] = [1]
    with pytest.raises(ValueError, match="dimensions"):
        run_benchmark(manifest, judgments, repo, mix_vectors=mix)


def test_rejects_stale_rights_hash_split_and_leakage(setup_catalogue):
    repo, _, manifest, judgments = setup_catalogue
    items = manifest.items
    with pytest.raises(ValueError, match="hash"):
        run_benchmark(replace(manifest, items=(replace(items[0], sha256="wrong"), *items[1:])), judgments, repo)
    with pytest.raises(ValueError, match="selected split"):
        run_benchmark(manifest, [replace(judgments[0], candidate_id="outside")], repo)
    with pytest.raises(ValueError, match="leaks"):
        run_benchmark(replace(manifest, items=(items[0], replace(items[1], split="train", artist_id=items[0].artist_id), items[2])), judgments, repo)
    changed = replace(items[1].permissions, lyrics_analysis=True)
    repo.approve_rights(RightsRecord("rights-1", "source", "owner", "license", "evidence",
                                    changed, True))
    with pytest.raises(ValueError, match="permissions changed"):
        run_benchmark(manifest, judgments, repo)
    repo.approve_rights(RightsRecord("rights-1", "source", "owner", "license", "evidence",
                                    items[1].permissions, False))
    with pytest.raises(ValueError, match="ineligible"):
        run_benchmark(manifest, judgments, repo)


def test_cli_exclusive_output_and_input_hashes(setup_catalogue, tmp_path):
    _, url, manifest, judgments = setup_catalogue
    manifest_path = tmp_path / "manifest.json"
    manifest.save(manifest_path)
    judgments_path = tmp_path / "judgments.json"
    from dataclasses import asdict
    judgments_path.write_text(json.dumps([asdict(j) for j in judgments]))
    output = tmp_path / "report.json"
    args = ["--database-url", url, "--manifest", str(manifest_path), "--judgments",
            str(judgments_path), "--output", str(output)]
    assert main(args) == 0
    result = json.loads(output.read_text())
    assert result["inputs"]["manifest_sha256"] == hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assert result["baselines"]["B1"]["status"] == "unavailable"
    assert result["upload_job_latencies"] == {"status": "not_measured"}
    with pytest.raises(FileExistsError):
        main(args)
    for malformed in ({}, [None], [{"query_id": "x"}], [{"query_id": "x", "candidate_id": "y",
                                                       "aspect": "rhythm", "relevance": None}]):
        judgments_path.write_text(json.dumps(malformed))
        with pytest.raises(ValueError, match="judgment"):
            main(args[:-1] + [str(tmp_path / "other.json")])


def test_calibrated_benchmark_uses_held_out_data_and_declared_latency(setup_catalogue, tmp_path):
    repo, url, manifest, judgments = setup_catalogue
    entries = {aspect: {"active": False, "inactive_reason": "insufficient_train",
                        "feature_version": None, "train": {"positive": 0, "negative": 0},
                        "validation": {"positive": 0, "negative": 0}, "points": []}
               for aspect in ASPECTS}
    entries["rhythm"] = {"active": True, "inactive_reason": None, "feature_version": "v1",
                         "train": {"positive": 2, "negative": 2},
                         "validation": {"positive": 2, "negative": 2},
                         "points": [[0.0, 0.0], [1.0, 0.2]]}
    manifest_hash = hashlib.sha256(
        json.dumps(asdict(manifest), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    calibrator = Calibrator("sonaris-manifest-v1", manifest_hash, ANALYSIS_VERSION, entries)
    q, a, b = (item.track_id for item in manifest.items)
    compared = run_benchmark(manifest, judgments, repo, calibrator=calibrator)
    assert compared["baselines"]["B2"]["rankings"]["overall"][q] == [b, a]
    assert compared["baselines"]["B2_calibrated"]["rankings"]["overall"][q] == [a, b]
    with pytest.raises(ValueError, match="manifest mismatch"):
        run_benchmark(replace(manifest, seed="different"), judgments, repo, calibrator=calibrator)

    manifest_path, judgments_path = tmp_path / "manifest.json", tmp_path / "judgments.json"
    artifact, timings = tmp_path / "calibration.json", tmp_path / "timings.json"
    manifest.save(manifest_path)
    judgments_path.write_text(json.dumps([asdict(j) for j in judgments]))
    calibrator.save(artifact)
    timings.write_text(json.dumps({"queue": [0.01, 0.03], "upload_analysis": [0.2, 0.4]}))
    output = tmp_path / "calibrated-report.json"
    assert main(["--database-url", url, "--manifest", str(manifest_path),
                 "--judgments", str(judgments_path), "--calibration", str(artifact),
                 "--measured-latencies", str(timings), "--output", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["baselines"]["B2_calibrated"]["rankings"]["overall"][q] == [a, b]
    assert report["upload_job_latencies"]["queue"]["count"] == 2
    assert report["inputs"]["calibration_sha256"] == hashlib.sha256(artifact.read_bytes()).hexdigest()
    timings.write_text(json.dumps({"queue": [True], "upload_analysis": [0.2]}))
    with pytest.raises(ValueError, match="measured latencies"):
        main(["--database-url", url, "--manifest", str(manifest_path),
              "--judgments", str(judgments_path), "--measured-latencies", str(timings),
              "--output", str(tmp_path / "invalid-report.json")])
