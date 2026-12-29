import pytest


@pytest.fixture(autouse=True)
def clear_inherited_sonaris_environment(monkeypatch):
    monkeypatch.delenv("SONARIS_LOCAL_OBJECT_ROOT", raising=False)
    monkeypatch.delenv("SONARIS_DATABASE_URL", raising=False)
