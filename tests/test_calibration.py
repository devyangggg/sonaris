import json
import math
from dataclasses import replace

import pytest

from sonaris.calibration import Calibrator, fit, main
from sonaris.domain import ANALYSIS_VERSION, Analysis, AspectFeature, Candidate, Permissions
from sonaris.evaluation import Judgment, Manifest, ManifestItem


PERMISSIONS = Permissions(catalogue_storage=True, catalogue_analysis=True,
                          recommendation_visibility=True, model_training=True)


class Repository:
    def __init__(self, candidates):
        self.candidates = candidates

    def get_candidate(self, track_id):
        return self.candidates.get(track_id)


@pytest.fixture
def inputs(tmp_path):
    items, candidates, judgments = [], {}, []
    for split in ("train", "validation", "test"):
        for i in range(4):
            for role in ("q", "c"):
                track_id = f"{split}-{i}-{role}"
                digest = track_id
                similarity = 0.2 if i < 2 else 0.8
                cosine = 2 * similarity - 1
                vector = (1.0, 0.0) if role == "q" else (cosine, math.sqrt(1 - cosine ** 2))
                feature = AspectFeature("rhythm", "ready", vector, {}, "feature-v1")
                analysis = Analysis(digest, 1.0, ANALYSIS_VERSION, {"rhythm": feature})
                candidates[track_id] = Candidate(track_id, digest, track_id, "artist", analysis, PERMISSIONS)
                items.append(ManifestItem(track_id, track_id, track_id, digest, PERMISSIONS, True, split))
            judgments.append(Judgment(f"{split}-{i}-q", f"{split}-{i}-c", "rhythm", float(i >= 2)))
    path = tmp_path / "manifest.json"
    Manifest("sonaris-manifest-v1", "seed", tuple(items)).save(path)
    return path, Repository(candidates), judgments


def test_fit_is_monotonic_and_round_trips(inputs, tmp_path):
    path, repo, judgments = inputs
    calibrator = fit(path, repo, judgments[:8])
    assert calibrator.aspects["rhythm"]["active"]
    assert calibrator.aspects["rhythm"]["inactive_reason"] is None
    assert calibrator.aspects["rhythm"]["train"] == {"positive": 2, "negative": 2}
    assert calibrator.aspects["rhythm"]["validation"] == {"positive": 2, "negative": 2}
    scores = [calibrator.score("rhythm", x / 100) for x in range(101)]
    assert scores == sorted(scores)
    assert scores[20] == pytest.approx(0)
    assert scores[80] == pytest.approx(1)
    assert calibrator.score("bass", 0.37) == 0.37
    output = tmp_path / "calibrator.json"
    calibrator.save(output)
    assert Calibrator.load(output) == calibrator
    with pytest.raises(FileExistsError):
        calibrator.save(output)


def test_rejects_test_and_cross_split_observations(inputs):
    path, repo, judgments = inputs
    with pytest.raises(ValueError, match="test"):
        fit(path, repo, judgments)
    with pytest.raises(ValueError, match="share a split"):
        fit(path, repo, [Judgment("train-0-q", "validation-0-c", "rhythm", 0)])


def test_current_rights_and_hash_are_required(inputs):
    path, repo, judgments = inputs
    key = "validation-0-q"
    original = repo.candidates[key]
    repo.candidates[key] = replace(original, rights=replace(PERMISSIONS, model_training=False))
    with pytest.raises(PermissionError):
        fit(path, repo, judgments[:8])
    repo.candidates[key] = replace(original, rights=replace(PERMISSIONS, public_derived_demo=True))
    with pytest.raises(PermissionError, match="differ from manifest"):
        fit(path, repo, judgments[:8])
    repo.candidates[key] = replace(original, sha256="different")
    with pytest.raises(ValueError, match="hash"):
        fit(path, repo, judgments[:8])
    del repo.candidates[key]
    with pytest.raises(PermissionError):
        fit(path, repo, judgments[:8])


def test_insufficient_and_unhelpful_validation_fall_back(inputs):
    path, repo, judgments = inputs
    calibrator = fit(path, repo, judgments[:3] + judgments[4:8])
    assert not calibrator.aspects["rhythm"]["active"]
    assert calibrator.aspects["rhythm"]["inactive_reason"] == "insufficient_train"
    assert calibrator.score("rhythm", 0.3) == 0.3
    assert fit(path, repo, judgments[:4] + judgments[4:7]).aspects["rhythm"]["inactive_reason"] == "insufficient_validation"
    # Reversing validation labels makes the training mapping worse than raw.
    changed = judgments[:4] + [replace(j, relevance=1 - j.relevance) for j in judgments[4:8]]
    rejected = fit(path, repo, changed)
    assert rejected.aspects["rhythm"]["inactive_reason"] == "no_improvement"
    assert rejected.score("rhythm", 0.3) == 0.3


def test_stale_and_malformed_artifacts_rejected(inputs, tmp_path):
    path, repo, judgments = inputs
    artifact = tmp_path / "model.json"
    fit(path, repo, judgments[:8]).save(artifact)
    original = json.loads(artifact.read_text())
    for mutate in (
        lambda d: d.update(analysis_version="old"),
        lambda d: d.update(version="old"),
        lambda d: d["aspects"]["rhythm"].update(points=[[0.8, 0.1], [0.2, 0.9]]),
        lambda d: d["aspects"]["rhythm"].update(train={"positive": -1, "negative": 2}),
    ):
        data = json.loads(json.dumps(original))
        mutate(data)
        artifact.write_text(json.dumps(data))
        with pytest.raises(ValueError):
            Calibrator.load(artifact)


def test_assert_compatible_checks_manifest_and_feature_versions(inputs):
    path, repo, judgments = inputs
    calibrator = fit(path, repo, judgments[:8])
    manifest = Manifest.load(path)
    calibrator.assert_compatible(manifest, analysis_version=ANALYSIS_VERSION,
                                 feature_versions={"rhythm": "feature-v1"})
    calibrator.assert_compatible(manifest, analysis_version=ANALYSIS_VERSION,
                                 feature_versions={})
    with pytest.raises(ValueError, match="manifest"):
        calibrator.assert_compatible(replace(manifest, seed="different"),
                                     analysis_version=ANALYSIS_VERSION,
                                     feature_versions={"rhythm": "feature-v1"})
    with pytest.raises(ValueError, match="analysis version"):
        calibrator.assert_compatible(manifest, analysis_version="old",
                                     feature_versions={"rhythm": "feature-v1"})
    with pytest.raises(ValueError, match="feature version"):
        calibrator.assert_compatible(manifest, analysis_version=ANALYSIS_VERSION,
                                     feature_versions={"rhythm": "old"})


def test_cli_rejects_invalid_judgments_and_closes_connection(inputs, tmp_path, monkeypatch):
    path, repo, _ = inputs
    judgments = tmp_path / "judgments.json"
    output = tmp_path / "output.json"
    for text in ("{", "{}", "[42]"):
        judgments.write_text(text)
        with pytest.raises(ValueError, match="judgments"):
            main([str(path), str(judgments), str(output)])

    class Connection:
        closed = False

        def close(self):
            self.closed = True

    repo.db = Connection()
    monkeypatch.setattr("sonaris.calibration.CatalogRepository", lambda url: repo)
    judgments.write_text('[{"query_id":"missing","candidate_id":"missing","aspect":"rhythm","relevance":0}]')
    with pytest.raises(ValueError, match="absent"):
        main([str(path), str(judgments), str(output), "--database-url", "sqlite:///:memory:"])
    assert repo.db.closed


def test_incompatible_analysis_is_rejected(inputs):
    path, repo, judgments = inputs
    key = "train-0-c"
    candidate = repo.candidates[key]
    repo.candidates[key] = replace(candidate, analysis=replace(candidate.analysis, version="old"))
    with pytest.raises(ValueError, match="stale"):
        fit(path, repo, judgments[:8])
