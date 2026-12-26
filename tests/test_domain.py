import math

import pytest

from sonaris.config import Settings
from sonaris.domain import ASPECTS, TOP_RESULTS, Analysis, AspectFeature, Permissions, SearchOptions


def feature(**overrides):
    values = dict(aspect="rhythm", state="ready", vector=(0.5, 1.0), descriptors={}, version="v1")
    return AspectFeature(**(values | overrides))


def test_registry_and_default_permissions():
    assert len(ASPECTS) == len(set(ASPECTS)) == 10
    assert TOP_RESULTS == 5
    assert not any(vars(Permissions()).values())
    assert SearchOptions().aspects == ASPECTS


@pytest.mark.parametrize("changes", [
    {"aspect": "unknown"}, {"state": "unknown"}, {"vector": ()},
    {"vector": (math.nan,)}, {"vector": None},
    {"state": "missing_input", "vector": (1.0,)},
])
def test_invalid_features_rejected(changes):
    with pytest.raises(ValueError):
        feature(**changes)


def test_missing_and_low_confidence_features():
    assert feature(state="missing_input", vector=None).vector is None
    assert feature(state="low_confidence", vector=None).vector is None


def test_analysis_feature_keys_match():
    with pytest.raises(ValueError):
        Analysis("hash", 1.0, "v1", {"bass": feature()})


@pytest.mark.parametrize("kwargs", [
    {"aspects": ()}, {"aspects": ("bogus",)}, {"aspects": ("bass", "bass")},
    {"weights": {"bass": -1}}, {"weights": {"bass": math.inf}},
    {"weights": {"bogus": 1}},
])
def test_invalid_search_options(kwargs):
    with pytest.raises(ValueError):
        SearchOptions(**kwargs)


def test_environment_configuration(monkeypatch):
    monkeypatch.setenv("SONARIS_MAX_UPLOAD_BYTES", "1234")
    assert Settings.from_env().max_upload_bytes == 1234
    monkeypatch.setenv("SONARIS_JOB_TTL_SECONDS", "0")
    with pytest.raises(ValueError):
        Settings.from_env()
