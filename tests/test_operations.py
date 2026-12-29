import json

import pytest

from sonaris.catalogue import CatalogRepository
from sonaris.domain import ANALYSIS_VERSION, Permissions, RightsRecord
from sonaris.operations import inventory, main
from sonaris.storage import LocalObjectStore, ObjectStore


@pytest.fixture
def catalogue(tmp_path):
    path = tmp_path / "catalogue.db"
    store = LocalObjectStore(tmp_path / "objects")
    repository = CatalogRepository(f"sqlite:///{path}", object_store=store)
    repository.init_schema()
    yield repository, path, store
    repository.db.close()


def add_track(repository, number, *, verified=True, training=False, analyzed=False, visible=True):
    rights = RightsRecord(
        rights_id=f"rights{number}", source_id=f"source{number}", owner_id="owner",
        license_identifier="license", evidence="evidence", verified=verified,
        permissions=Permissions(catalogue_storage=True, catalogue_analysis=True,
                                recommendation_visibility=visible, model_training=training),
    )
    repository.approve_rights(rights)
    repository._execute("INSERT INTO assets VALUES (?, ?)", (f"hash{number}", f"catalog/{number}"))
    repository._execute("INSERT INTO tracks VALUES (?, ?, ?, ?, ?)",
                        (f"track{number}", f"hash{number}", f"rights{number}", "", ""))
    if analyzed:
        repository._execute("INSERT INTO analyses VALUES (?, ?, ?, ?)",
                            (f"track{number}", ANALYSIS_VERSION, "{}", 0))


def test_empty_inventory(catalogue):
    repository, _, _ = catalogue
    report = inventory(repository)
    assert report["catalogue"] == {
        "eligible_tracks": 0,
        "training_permission": {"permitted": 0, "not_permitted": 0},
        "analysis_readiness": {"analyzed": 0, "not_analyzed": 0},
        "rights_source": {},
    }
    assert report["latencies"] == "not_measured"
    assert report["object_usage"] == {"catalog/": {"objects": 0, "bytes": 0},
                                      "queries/": {"objects": 0, "bytes": 0}}


def test_mixed_rights_usage_and_latency(catalogue, tmp_path):
    repository, _, store = catalogue
    add_track(repository, 1, training=True, analyzed=True)
    add_track(repository, 2)
    add_track(repository, 3, verified=False)
    add_track(repository, 4, visible=False)
    add_track(repository, 5)
    source = tmp_path / "numeric"
    source.write_bytes(bytes(range(12)))
    store.upload(source, "catalog/one")
    store.upload(source, "catalog/two")
    store.upload(source, "queries/one")
    store.upload(source, "other/ignored")
    report = inventory(repository, {"source1": "open_licensed", "source2": "contributed"},
                       {"queue": [1, 2, 3]})
    assert report["catalogue"] == {
        "eligible_tracks": 3,
        "training_permission": {"permitted": 1, "not_permitted": 2},
        "analysis_readiness": {"analyzed": 1, "not_analyzed": 2},
        "rights_source": {"open_licensed": 1, "contributed": 1, "unknown": 1},
    }
    assert report["object_usage"] == {"catalog/": {"objects": 2, "bytes": 24},
                                      "queries/": {"objects": 1, "bytes": 12}}
    assert report["latencies"]["queue"] == {"count": 3, "p50_s": 2, "p95_s": 2.9}
    assert inventory(repository)["catalogue"]["rights_source"] == {"unknown": 3}


@pytest.mark.parametrize("categories,latencies", [
    ([], None), ({"source": ""}, None), ({"": "open_licensed"}, None),
    ({"source": "licensed"}, None), ({"source": "unknown"}, None),
    ({"source": ["contributed"]}, None),
    (None, []), (None, {"queue": "3"}), (None, {"queue": [True]}),
    (None, {"queue": [-1]}), (None, {"queue": [float("nan")]}),
])
def test_invalid_inputs(catalogue, categories, latencies):
    with pytest.raises(ValueError):
        inventory(catalogue[0], categories, latencies)


def test_cli_existing_inputs_and_exclusive_output(catalogue, tmp_path, monkeypatch):
    _, path, store = catalogue
    monkeypatch.setenv("SONARIS_LOCAL_OBJECT_ROOT", str(store.root))
    database_url = f"sqlite:///{path}"
    monkeypatch.setenv("SONARIS_DATABASE_URL", database_url)
    output = tmp_path / "report.json"
    args = ["--database-url", database_url, "--output", str(output)]
    assert main(args) == 0
    original = output.read_text()
    assert json.loads(original)["provenance"]["latencies"] == "not_measured"
    with pytest.raises(FileExistsError):
        main(args)
    assert output.read_text() == original
    with pytest.raises(ValueError, match="existing SQLite"):
        main(["--database-url", f"sqlite:///{tmp_path / 'missing'}", "--output", str(tmp_path / "x")])
    assert not (tmp_path / "missing").exists()


def test_local_listing_pages(catalogue, tmp_path):
    store = catalogue[2]
    source = tmp_path / "numeric"
    source.write_bytes(b"1234")
    for key in ("catalog/a", "catalog/b", "catalog/c"):
        store.upload(source, key)
    first, cursor = store.list_object_sizes("catalog/", limit=2)
    second, end = store.list_object_sizes("catalog/", limit=2, cursor=cursor)
    assert first + second == [("catalog/a", 4), ("catalog/b", 4), ("catalog/c", 4)]
    assert end is None


def test_s3_listing_pages_without_download(catalogue):
    class Client:
        def list_objects_v2(self, **kwargs):
            assert kwargs["Bucket"] == "private"
            assert kwargs["Prefix"] in {"catalog/", "queries/"}
            if kwargs["Prefix"] == "queries/":
                return {"Contents": [{"Key": "queries/a", "Size": 2}]}
            if "ContinuationToken" not in kwargs:
                return {"Contents": [{"Key": "catalog/a", "Size": 3}],
                        "NextContinuationToken": "next"}
            assert kwargs["ContinuationToken"] == "next"
            return {"Contents": [{"Key": "catalog/b", "Size": 5}]}

    store = ObjectStore.__new__(ObjectStore)
    store.bucket = "private"
    store.client = Client()
    catalogue[0].object_store = store
    assert inventory(catalogue[0])["object_usage"] == {
        "catalog/": {"objects": 2, "bytes": 8}, "queries/": {"objects": 1, "bytes": 2}}
