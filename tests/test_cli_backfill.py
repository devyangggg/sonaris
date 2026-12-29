import hashlib
import json
from dataclasses import asdict, replace

import numpy as np
import soundfile as sf

from sonaris.catalogue import CatalogRepository
from sonaris.cli import main
from sonaris.domain import ANALYSIS_VERSION, Analysis, AspectFeature, Permissions, RightsRecord
from sonaris.storage import LocalObjectStore


def test_backfill_preserves_analyses_rights_and_is_idempotent(tmp_path, monkeypatch, capsys):
    root = tmp_path / "objects"
    monkeypatch.setenv("SONARIS_LOCAL_OBJECT_ROOT", str(root))
    url = f"sqlite:///{tmp_path / 'catalogue.db'}"
    monkeypatch.setenv("SONARIS_DATABASE_URL", url)
    store = LocalObjectStore(root)
    repo = CatalogRepository(url, object_store=store)
    repo.init_schema()
    permissions = Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True)
    ids = []
    analyses = []
    for i in range(3):
        rights = RightsRecord(f"r{i}", f"s{i}", "owner", "license", "evidence", permissions, True)
        repo.approve_rights(rights)
        path = tmp_path / f"{i}.wav"
        sf.write(path, np.random.default_rng(i).normal(0, .1, 22050 * 5), 22050)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        feature = AspectFeature("overall", "ready", (1.0, 0.0), {}, ANALYSIS_VERSION)
        analysis = Analysis(digest, 5, ANALYSIS_VERSION, {"overall": feature})
        ids.append(repo.register_file(path, rights_id=rights.rights_id, title="Title", artist="Artist", owner_id="owner", analysis=analysis))
        analyses.append(analysis)
        if i == 2:
            repo.approve_rights(replace(rights, verified=False))
    repo.save_analysis(ids[1], replace(analyses[1], recording_fingerprint="already-present"))
    legacy = replace(analyses[0], version="old")
    repo.save_analysis(ids[0], legacy)
    # Existing pre-fingerprint JSON remains readable.
    old = asdict(analyses[0])
    del old["recording_fingerprint"]
    repo._execute("UPDATE analyses SET data=? WHERE track_id=? AND version=?", (json.dumps(old), ids[0], ANALYSIS_VERSION))
    assert repo.get_candidate(ids[0]).analysis.recording_fingerprint is None
    main(["--database-url", url, "backfill-fingerprints"])
    assert json.loads(capsys.readouterr().out) == {"updated_tracks": 1}
    updated = repo.get_candidate(ids[0]).analysis
    assert updated.recording_fingerprint
    assert replace(updated, recording_fingerprint=None) == analyses[0]
    assert repo.get_candidate(ids[1]).analysis.recording_fingerprint == "already-present"
    assert repo.get_candidate(ids[2]) is None
    historical = repo._execute("SELECT data FROM analyses WHERE track_id=? AND version=?", (ids[0], "old")).fetchone()
    assert json.loads(historical["data"]) == asdict(legacy) | {"features": {"overall": asdict(legacy.features["overall"]) | {"vector": [1.0, 0.0], "quality": []}}}
    main(["--database-url", url, "backfill-fingerprints"])
    assert json.loads(capsys.readouterr().out) == {"updated_tracks": 0}


def test_conditional_save_does_not_overwrite_concurrent_analysis(tmp_path):
    repo = CatalogRepository(f"sqlite:///{tmp_path / 'test.db'}")
    repo.init_schema()
    rights = RightsRecord("r", "s", "owner", "license", "evidence",
                          Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True), True)
    repo.approve_rights(rights)
    path = tmp_path / "input.wav"
    sf.write(path, np.zeros(22050), 22050)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    original = Analysis(digest, 1, ANALYSIS_VERSION, {})
    track = repo.register_file(path, rights_id="r", title="t", artist="a", owner_id="owner", analysis=original)
    newer = replace(original, duration_s=2)
    repo.save_analysis(track, newer)
    assert not repo.save_analysis(track, replace(original, recording_fingerprint="fingerprint"), expected_analysis=original)
    assert repo.get_candidate(track).analysis == newer
