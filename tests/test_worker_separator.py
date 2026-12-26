"""Worker startup must opt in to and reuse the configured separator."""

import sys
from types import ModuleType

import pytest

from sonaris import worker
from sonaris.config import Settings


def test_worker_separator_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("SONARIS_DATABASE_URL", f"sqlite:///{tmp_path / 'catalogue.db'}")
    monkeypatch.setenv("SONARIS_LOCAL_OBJECT_ROOT", str(tmp_path / "objects"))
    monkeypatch.setattr(sys, "argv", ["worker", "--once"])
    created = []
    analyzers = []
    module = ModuleType("sonaris.demucs_separator")

    class FakeSeparator:
        def __init__(self, *, device):
            self.device = device
            created.append(self)

    module.DemucsSeparator = FakeSeparator
    monkeypatch.setitem(sys.modules, "sonaris.demucs_separator", module)
    monkeypatch.setattr(worker, "run_once", lambda repo, store, analyzer, worker_id: analyzers.append(analyzer))

    monkeypatch.delenv("SONARIS_SEPARATOR", raising=False)
    worker.main()
    assert not created
    assert analyzers[-1].separator is None

    monkeypatch.setenv("SONARIS_SEPARATOR", "demucs")
    monkeypatch.setenv("SONARIS_DEMUCS_DEVICE", "custom-device")
    worker.main()
    assert len(created) == 1
    assert created[0].device == "custom-device"
    assert analyzers[-1].separator is created[0]


def test_worker_separator_failure_is_not_silenced(monkeypatch):
    monkeypatch.setenv("SONARIS_SEPARATOR", "demucs")
    monkeypatch.setattr(sys, "argv", ["worker", "--once"])
    module = ModuleType("sonaris.demucs_separator")

    def fail(*, device):
        raise RuntimeError("Install the separator extra")

    module.DemucsSeparator = fail
    monkeypatch.setitem(sys.modules, "sonaris.demucs_separator", module)
    with pytest.raises(RuntimeError, match="separator extra"):
        worker.main()


def test_separator_settings_validation(monkeypatch):
    monkeypatch.delenv("SONARIS_DEMUCS_DEVICE", raising=False)
    monkeypatch.setenv("SONARIS_SEPARATOR", "demucs")
    assert Settings.from_env().demucs_device == "cpu"
    monkeypatch.setenv("SONARIS_SEPARATOR", "unknown")
    with pytest.raises(ValueError, match="SONARIS_SEPARATOR"):
        Settings.from_env()
