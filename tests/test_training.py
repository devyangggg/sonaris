import json
import subprocess
import sys

import numpy as np
import pytest

from sonaris.domain import Permissions
from sonaris.evaluation import Manifest, ManifestItem
from sonaris.training import Triplet, load_adapter, train_adapter


TRAINING = Permissions(catalogue_storage=True, catalogue_analysis=True,
                       recommendation_visibility=True, model_training=True)
SEARCH = Permissions(catalogue_storage=True, catalogue_analysis=True,
                     recommendation_visibility=True)


def make_manifest():
    items = []
    for i in range(10):
        split = "train" if i < 3 or i == 9 else "validation" if i < 6 else "test"
        rights = SEARCH if i == 9 else TRAINING
        items.append(ManifestItem(str(i), f"recording{i}", f"artist{i}", f"hash{i}",
                                  rights, True, split))
    return Manifest("sonaris-manifest-v1", "seed", tuple(items))


def vectors():
    points = [(0, 0), (2, 0), (0, 1)] * 3 + [(2, 0)]
    return {str(i): {"rhythm": point} for i, point in enumerate(points)}


def test_trains_real_projection_and_gates_on_validation(tmp_path):
    labels = [Triplet("0", "1", "2", "rhythm"), Triplet("3", "4", "5", "rhythm"),
              Triplet("6", "7", "8", "rhythm"), Triplet("0", "9", "2", "rhythm")]
    path = tmp_path / "adapter.npz"
    report = train_adapter(make_manifest(), vectors(), labels, aspect="rhythm", checkpoint=path)
    matrix, metadata = load_adapter(path)
    assert not np.allclose(matrix, np.eye(2))
    assert report["train_triplets"] == 1
    assert report["validation_triplets"] == 1
    assert report["rejected_triplets"] == 2
    assert report["baseline_validation"]["accuracy"] == 0
    assert report["adapter_validation"]["accuracy"] == 1
    assert report["active"] and metadata["active"]
    with pytest.raises(FileExistsError):
        train_adapter(make_manifest(), vectors(), labels, aspect="rhythm", checkpoint=path)


def test_no_authorized_labels_and_no_validation_never_activate(tmp_path):
    no_labels = train_adapter(make_manifest(), vectors(), [Triplet("0", "9", "2", "rhythm")],
                              aspect="rhythm", checkpoint=tmp_path / "absent.npz")
    assert no_labels["status"] == "not_trained"
    assert not (tmp_path / "absent.npz").exists()
    no_validation = train_adapter(make_manifest(), vectors(), [Triplet("0", "1", "2", "rhythm")],
                                  aspect="rhythm")
    assert no_validation["status"] == "trained"
    assert no_validation["baseline_validation"] is None
    assert not no_validation["active"]


def test_training_command_reports_no_labels_and_trains_labeled_input(tmp_path):
    manifest = make_manifest()
    manifest = Manifest(manifest.version, manifest.seed, manifest.items[:9])
    manifest_path = tmp_path / "manifest.json"
    manifest.save(manifest_path)
    vectors_path = tmp_path / "vectors.json"
    vectors_path.write_text(json.dumps(vectors()))
    triplets_path = tmp_path / "triplets.json"
    triplets_path.write_text("[]")
    checkpoint = tmp_path / "adapter.npz"
    output = tmp_path / "empty-report.json"
    command = [sys.executable, "-m", "sonaris.training", "--manifest", str(manifest_path),
               "--vectors", str(vectors_path), "--triplets", str(triplets_path),
               "--aspect", "rhythm", "--checkpoint", str(checkpoint), "--output"]
    subprocess.run([*command, str(output)], check=True)
    assert json.loads(output.read_text())["status"] == "not_trained"
    assert not checkpoint.exists()
    triplets_path.write_text(json.dumps([
        {"anchor": "0", "positive": "1", "negative": "2", "aspect": "rhythm"},
        {"anchor": "3", "positive": "4", "negative": "5", "aspect": "rhythm"}]))
    output = tmp_path / "trained-report.json"
    subprocess.run([*command, str(output)], check=True)
    assert json.loads(output.read_text())["active"]
    assert checkpoint.exists()
