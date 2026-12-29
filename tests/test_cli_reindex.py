"""Administrative reindexing never serves or silently upgrades stale drum vectors."""

from dataclasses import replace
from types import SimpleNamespace
import hashlib
import itertools
import json
import wave

from sonaris.analyzer import Analyzer
from sonaris.catalogue import CatalogRepository
from sonaris.cli import main
from sonaris.domain import ANALYSIS_VERSION, Analysis, AspectFeature, Permissions, RightsRecord
from sonaris.storage import LocalObjectStore
from sonaris.worker import run_once


def test_reindex_replaces_legacy_drum_analysis_without_duplicate_jobs(tmp_path, monkeypatch, capsys):
    store = LocalObjectStore(tmp_path / "objects")
    monkeypatch.setenv("SONARIS_LOCAL_OBJECT_ROOT", str(store.root))
    database_url = f"sqlite:///{tmp_path / 'catalogue.db'}"
    monkeypatch.setenv("SONARIS_DATABASE_URL", database_url)
    repo = CatalogRepository(database_url, object_store=store)
    repo.init_schema()
    rights = RightsRecord(
        "reviewed", "source", "owner", "CC0", "evidence",
        Permissions(catalogue_storage=True, catalogue_analysis=True,
                    recommendation_visibility=True), True,
    )
    repo.approve_rights(rights)
    source = tmp_path / "numeric.wav"
    with wave.open(str(source), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(22050)
        output.writeframes(b"\x00\x01\x00\xff" * (22050 * 3 // 2))
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    legacy = Analysis(digest, 3.0, "dsp-v1", {
        "drums": AspectFeature("drums", "ready", (1.0, 0.0),
                               {"method": "mix attack proxy"}, "dsp-v1"),
    })
    track_id = repo.register_file(source, rights_id="reviewed", title="Numeric",
                                  artist="Synthetic", owner_id="owner", analysis=legacy)
    repo.enqueue_analysis_job("old-job", track_id, version="dsp-v1")
    ids = itertools.count()
    monkeypatch.setattr("sonaris.cli.uuid4", lambda: SimpleNamespace(hex=f"z-active-{next(ids)}"))
    assert repo.get_candidate(track_id) is None
    assert repo.get_track(track_id)["analysis_status"] == "not_run"

    for attempt in range(2):
        main(["--database-url", database_url, "reindex-catalogue"])
        report = json.loads(capsys.readouterr().out)
        assert report == {"analysis_version": ANALYSIS_VERSION, "pending_tracks": 1}
    assert repo._execute("SELECT COUNT(*) FROM analysis_jobs WHERE track_id=? AND version=?",
                         (track_id, ANALYSIS_VERSION)).fetchone()[0] == 1
    assert run_once(repo, store, Analyzer(), "worker")
    assert repo.get_analysis_job("old-job")["error"]["code"] == "stale_version"
    assert repo.get_candidate(track_id) is None
    assert run_once(repo, store, Analyzer(), "worker")
    current = repo.get_candidate(track_id)
    assert current is not None
    assert current.analysis.version == ANALYSIS_VERSION
    assert current.analysis.features["drums"].state == "missing_input"
    assert current.analysis.features["drums"].vector is None
    assert repo._execute("SELECT COUNT(*) FROM analyses WHERE track_id=?",
                         (track_id,)).fetchone()[0] == 2
    main(["--database-url", database_url, "reindex-catalogue"])
    assert json.loads(capsys.readouterr().out)["pending_tracks"] == 0

    for _ in range(2):
        main(["--database-url", database_url, "reindex-catalogue", "--refresh-stems"])
        assert json.loads(capsys.readouterr().out)["pending_tracks"] == 1
    assert repo._execute(
        "SELECT COUNT(*) FROM analysis_jobs WHERE track_id=? AND version=? AND status='queued'",
        (track_id, ANALYSIS_VERSION),
    ).fetchone()[0] == 1
    ready_drums = AspectFeature("drums", "ready", (1.0, 0.0), {}, ANALYSIS_VERSION)
    ready_analysis = replace(current.analysis, features={**current.analysis.features, "drums": ready_drums})
    repo.save_analysis(track_id, ready_analysis)
    main(["--database-url", database_url, "reindex-catalogue", "--refresh-stems"])
    assert json.loads(capsys.readouterr().out)["pending_tracks"] == 0
    repo.save_analysis(track_id, current.analysis)
    repo.approve_rights(replace(rights, verified=False))
    main(["--database-url", database_url, "reindex-catalogue", "--refresh-stems"])
    assert json.loads(capsys.readouterr().out)["pending_tracks"] == 0


def test_reindex_skips_revoked_rights(tmp_path, monkeypatch, capsys):
    store = LocalObjectStore(tmp_path / "objects")
    monkeypatch.setenv("SONARIS_LOCAL_OBJECT_ROOT", str(store.root))
    database_url = f"sqlite:///{tmp_path / 'catalogue.db'}"
    monkeypatch.setenv("SONARIS_DATABASE_URL", database_url)
    repo = CatalogRepository(database_url, object_store=store)
    repo.init_schema()
    permissions = Permissions(catalogue_storage=True, catalogue_analysis=True,
                              recommendation_visibility=True)
    rights = RightsRecord("reviewed", "source", "owner", "CC0", "evidence", permissions, True)
    repo.approve_rights(rights)
    source = tmp_path / "numeric.wav"
    with wave.open(str(source), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(22050)
        output.writeframes(b"\x01\x00" * (22050 * 3))
    repo.register_file(source, rights_id="reviewed", title="Numeric",
                       artist="Synthetic", owner_id="owner")
    repo.approve_rights(replace(rights, verified=False))
    main(["--database-url", database_url, "reindex-catalogue"])
    assert json.loads(capsys.readouterr().out)["pending_tracks"] == 0
