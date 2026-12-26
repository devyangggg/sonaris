"""The exported split must reflect current permissions and explicit identities."""
import hashlib
import json

import pytest

from sonaris.benchmark import main as benchmark_main
from sonaris.catalogue import CatalogRepository
from sonaris.domain import ANALYSIS_VERSION, Analysis, AspectFeature, Permissions, RightsRecord
from sonaris.evaluation import Manifest
from sonaris.manifest_export import freeze_catalogue, main


def register(repo, path, *, rights_id, training):
    path.write_bytes(f"numeric fixture {rights_id}".encode())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rights = RightsRecord(rights_id, rights_id, "curator", "self-generated", "generated test data",
                          Permissions(catalogue_storage=True, catalogue_analysis=True,
                                      recommendation_visibility=True, model_training=training), True)
    repo.approve_rights(rights)
    analysis = Analysis(digest, 3.0, ANALYSIS_VERSION, {
        "overall": AspectFeature("overall", "ready", (1.0, 0.0), {}, ANALYSIS_VERSION),
    })
    return repo.register_file(path, rights_id=rights_id, owner_id="curator", title=rights_id,
                              artist="Shared artist", analysis=analysis)


def test_curated_identities_and_training_rights_control_split(tmp_path):
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}")
    repo.init_schema()
    first = register(repo, tmp_path / "first", rights_id="first", training=True)
    second = register(repo, tmp_path / "second", rights_id="second", training=False)
    identities = {
        first: {"recording_id": "r1", "artist_id": "shared-artist"},
        second: {"recording_id": "r2", "artist_id": "shared-artist"},
    }
    frozen = freeze_catalogue(repo, identities, seed="fixed", train_fraction=1,
                              validation_fraction=0)
    assert [item.track_id for item in frozen.items] == [first]
    assert frozen.items[0].permissions.model_training is True
    assert freeze_catalogue(repo, identities, seed="fixed", train_fraction=1,
                            validation_fraction=0) == frozen
    with pytest.raises(ValueError, match="cover exactly"):
        freeze_catalogue(repo, {first: identities[first]})
    with pytest.raises(ValueError, match="nonempty"):
        freeze_catalogue(repo, {**identities, second: {"recording_id": " ", "artist_id": "x"}})
    repo.db.close()


def test_empty_catalogue_cannot_be_reported_as_a_frozen_dataset(tmp_path):
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'empty.db'}")
    repo.init_schema()
    with pytest.raises(ValueError, match="no approved, analyzed"):
        freeze_catalogue(repo, {})
    repo.db.close()


def test_cli_exports_once_and_refuses_duplicate_identity_keys(tmp_path):
    database = f"sqlite:///{tmp_path / 'test.db'}"
    repo = CatalogRepository(database)
    repo.init_schema()
    track_id = register(repo, tmp_path / "signal", rights_id="one", training=False)
    repo.db.close()
    identities = tmp_path / "identities.json"
    identities.write_text(json.dumps({track_id: {"recording_id": "r", "artist_id": "a"}}))
    output = tmp_path / "manifest.json"
    args = ["--database-url", database, "--identities", str(identities),
            "--train-fraction", "0", "--validation-fraction", "0", "--output", str(output)]
    assert main(args) == 0
    manifest = Manifest.load(output)
    assert len(manifest.items) == 1
    assert manifest.items[0].track_id == track_id
    assert manifest.items[0].split == "test"
    with pytest.raises(FileExistsError):
        main(args)
    identities.write_text(f'{{"{track_id}": {{"recording_id": "r", "recording_id": "duplicate", "artist_id": "a"}}}}')
    with pytest.raises(ValueError, match="duplicate JSON key"):
        main([*args[:-1], str(tmp_path / "second.json")])


def test_exported_manifest_drives_a_held_out_numeric_report(tmp_path):
    database = f"sqlite:///{tmp_path / 'catalogue.db'}"
    repo = CatalogRepository(database)
    repo.init_schema()
    tracks = [register(repo, tmp_path / f"signal-{i}", rights_id=f"r{i}", training=False)
              for i in range(3)]
    repo.db.close()
    identities = tmp_path / "identities.json"
    identities.write_text(json.dumps({
        track_id: {"recording_id": f"recording-{i}", "artist_id": f"artist-{i}"}
        for i, track_id in enumerate(tracks)
    }))
    manifest = tmp_path / "manifest.json"
    assert main(["--database-url", database, "--identities", str(identities),
                 "--train-fraction", "0", "--validation-fraction", "0",
                 "--seed", "fixed", "--output", str(manifest)]) == 0
    labels = tmp_path / "judgments.json"
    labels.write_text(json.dumps([{
        "query_id": tracks[0], "candidate_id": tracks[1],
        "aspect": "overall", "relevance": 1,
    }]))
    output = tmp_path / "report.json"
    assert benchmark_main(["--database-url", database, "--manifest", str(manifest),
                           "--judgments", str(labels), "--output", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["manifest_seed"] == "fixed"
    assert report["eligible_tracks"] == 3
    assert report["baselines"]["B0"]["metrics"]["overall"]["recall_at_5"] == 1
    assert report["baselines"]["B2"]["status"] == "available"
    assert report["baselines"]["B1"]["status"] == "unavailable"
