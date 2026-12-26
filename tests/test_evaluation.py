import json
import subprocess
import sys

import pytest

from sonaris.domain import Permissions
from sonaris.evaluation import (Judgment, Manifest, ManifestItem, compare_baselines,
                                evaluate_rankings, freeze_manifest, latency_report)


PERMITTED = Permissions(catalogue_storage=True, catalogue_analysis=True,
                        recommendation_visibility=True, model_training=True)
SEARCH_ONLY = Permissions(catalogue_storage=True, catalogue_analysis=True,
                          recommendation_visibility=True)


def item(track, artist, recording, digest, rights=PERMITTED, verified=True):
    return ManifestItem(track, recording, artist, digest, rights, verified)


def test_frozen_splits_group_transitive_identities_and_filter_rights(tmp_path):
    entries = [item("a", "one", "r1", "h1"), item("b", "one", "r2", "h2"),
               item("c", "two", "r3", "h2"), item("d", "three", "r4", "h4", SEARCH_ONLY),
               item("e", "four", "r5", "h5", PERMITTED, False)]
    manifest = freeze_manifest(entries, seed="synthetic", train_fraction=1, validation_fraction=0)
    assert {x.track_id for x in manifest.items} == {"a", "b", "c"}
    assert {x.split for x in manifest.items} == {"train"}
    assert freeze_manifest(reversed(entries), seed="synthetic", train_fraction=1,
                           validation_fraction=0) == manifest
    path = tmp_path / "manifest.json"
    manifest.save(path)
    assert Manifest.load(path) == manifest
    with pytest.raises(FileExistsError):
        manifest.save(path)
    all_test = freeze_manifest(entries, train_fraction=0, validation_fraction=0)
    assert {x.track_id for x in all_test.items} == {"a", "b", "c", "d"}


def test_load_rejects_leakage(tmp_path):
    manifest = Manifest("sonaris-manifest-v1", "x", (
        ManifestItem("a", "r1", "artist", "h1", PERMITTED, True, "train"),
        ManifestItem("b", "r2", "artist", "h2", PERMITTED, True, "test")))
    path = tmp_path / "invalid.json"
    manifest.save(path)
    with pytest.raises(ValueError, match="leaks"):
        Manifest.load(path)


def test_metrics_and_measured_latency():
    judgments = [Judgment("q", "a", "rhythm", 1), Judgment("q", "b", "rhythm", 1),
                 Judgment("missing", "c", "rhythm", 1)]
    rankings = {"rhythm": {"q": ["x", "a", "b"]}}
    report = evaluate_rankings(rankings, judgments)["rhythm"]
    assert report["queries"] == 2
    assert report["coverage"] == .5
    assert report["precision_at_5"] == pytest.approx(.2)
    assert report["recall_at_5"] == .5
    assert report["mrr_at_5"] == .25
    assert report["failures"] == ["missing"]
    assert compare_baselines({"B0": rankings}, judgments)["B0"]["rhythm"] == report
    assert latency_report({"retrieval": [1, 2, 3], "queue": []}) == {
        "queue": {"count": 0, "p50_s": None, "p95_s": None},
        "retrieval": {"count": 3, "p50_s": 2, "p95_s": 2.9}}
    with pytest.raises(ValueError):
        latency_report({"retrieval": [float("nan")]})


def test_evaluation_command_uses_local_judgments(tmp_path):
    manifest = freeze_manifest([item("a", "a", "a", "a"), item("b", "b", "b", "b")],
                               train_fraction=0, validation_fraction=0)
    path = tmp_path / "manifest.json"
    manifest.save(path)
    judgments = tmp_path / "judgments.json"
    judgments.write_text(json.dumps([{"query_id": "a", "candidate_id": "b",
                                      "aspect": "rhythm", "relevance": 1}]))
    rankings = tmp_path / "rankings.json"
    rankings.write_text(json.dumps({"B0": {"rhythm": {"a": ["b"]}}}))
    output = tmp_path / "report.json"
    subprocess.run([sys.executable, "-m", "sonaris.evaluation", "--manifest", str(path),
                    "--judgments", str(judgments), "--rankings", str(rankings),
                    "--output", str(output)], check=True)
    report = json.loads(output.read_text())
    assert report["baselines"]["B0"]["rhythm"]["mrr_at_5"] == 1
    assert report["eligible_tracks"] == 2
