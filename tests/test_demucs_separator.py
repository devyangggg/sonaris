import sys
import types

import numpy as np
import pytest
import soundfile as sf
from scipy.signal import resample_poly

from sonaris.analyzer import Analyzer
from sonaris.demucs_separator import DemucsSeparator


class Tensor:
    def __init__(self, data):
        self.data = data

    def detach(self):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return self.data


@pytest.fixture
def model(monkeypatch):
    class FakeDemucs:
        samplerate = 44100
        calls = []
        names = ("drums", "bass", "vocals", "other")
        gains = {"drums": 1.0, "bass": 0.0, "vocals": 0.0, "other": 1.0}

        def __init__(self, **kwargs):
            self.options = kwargs

        def separate_tensor(self, tensor, sr):
            self.calls.append((tensor.data.copy(), sr))
            audio = resample_poly(tensor.data, self.samplerate, sr, axis=1)
            return Tensor(audio), {
                name: Tensor(audio * self.gains[name]) for name in self.names
            }

    torch = types.ModuleType("torch")
    torch.from_numpy = Tensor
    demucs = types.ModuleType("demucs")
    api = types.ModuleType("demucs.api")
    api.Separator = FakeDemucs
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "demucs", demucs)
    monkeypatch.setitem(sys.modules, "demucs.api", api)
    return FakeDemucs


def test_stereo_original_rate_and_multiblock_alignment(tmp_path, model):
    rate = 32000
    frames = rate * 30 + 127
    t = np.arange(frames, dtype=np.float32) / rate
    source = np.column_stack((0.2 * np.sin(2 * np.pi * 211 * t),
                              0.1 * np.sin(2 * np.pi * 377 * t)))
    path = tmp_path / "stereo.wav"
    sf.write(path, source, rate, subtype="FLOAT")
    length = 30 * 22050 + (127 * 22050 + rate - 1) // rate
    separator = DemucsSeparator(device="cpu")
    stems = separator.separate(path, np.zeros(length, dtype=np.float32), 22050)
    assert separator._separator.options == {
        "model": "hf://adefossez/htdemucs", "device": "cpu", "shifts": 0,
        "split": True, "jobs": 0, "progress": False,
    }
    assert len(model.calls) == 2
    np.testing.assert_array_equal(model.calls[0][0], source[:rate * 30].T)
    np.testing.assert_array_equal(model.calls[1][0], source[rate * 30:].T)
    assert all(sr == rate for _, sr in model.calls)
    assert set(stems) == {"drums", "bass", "vocals"}
    assert all(stem.shape == (length,) and stem.dtype == np.float32 for stem in stems.values())
    expected = resample_poly(source.mean(axis=1), 22050, rate)
    np.testing.assert_allclose(stems["drums"][:-100], expected[:-100], atol=0.001)
    assert not np.any(stems["bass"])


def test_mono_is_duplicated_and_missing_stems_remain_missing(tmp_path, model):
    rate = 22050
    samples = np.sin(np.arange(rate * 3, dtype=np.float32) * 0.1) * 0.1
    path = tmp_path / "mono.wav"
    sf.write(path, samples, rate, subtype="FLOAT")
    model.names = ("drums",)
    stems = DemucsSeparator().separate(path, samples, rate)
    np.testing.assert_array_equal(model.calls[0][0][0], samples)
    np.testing.assert_array_equal(model.calls[0][0][1], samples)
    assert set(stems) == {"drums"}
    expected = resample_poly(resample_poly(samples, 2, 1), 1, 2)
    np.testing.assert_allclose(stems["drums"], expected, atol=1e-7)


def test_drums_only_model_output_is_available(tmp_path, model):
    rate = 22050
    samples = np.zeros(rate * 3, dtype=np.float32)
    samples[1000::5512] = 0.8
    path = tmp_path / "drums.wav"
    sf.write(path, samples, rate, subtype="FLOAT")
    model.names = ("drums",)
    model.gains = {"drums": 0.1}
    features = Analyzer(separator=DemucsSeparator()).analyze(path).features
    assert features["drums"].state == "ready"
    assert "estimated_stem" in features["drums"].quality
    assert features["bass"].state == "missing_input"
    assert features["vocals"].state == "missing_input"


@pytest.mark.parametrize("leakage", [0.0, 0.03])
def test_low_energy_drums_remain_unavailable_for_piano_like_audio(tmp_path, model, leakage):
    rate = 22050
    t = np.arange(rate * 3) / rate
    samples = np.zeros_like(t)
    for start in np.arange(0, 3, 0.5):
        age = t - start
        samples += np.where(age >= 0, np.exp(-4 * np.maximum(age, 0)) *
                            np.sin(2 * np.pi * 220 * age), 0) * 0.1
    path = tmp_path / "piano.wav"
    sf.write(path, samples, rate, subtype="FLOAT")
    model.gains = {"drums": leakage, "bass": 0.0, "vocals": leakage, "other": 1.0}
    features = Analyzer(separator=DemucsSeparator()).analyze(path).features
    for name in ("drums", "vocals"):
        assert features[name].state == "low_confidence"
        assert features[name].vector is None
        assert "estimated_stem" in features[name].quality


def test_multichannel_is_downmixed_before_separation(tmp_path, model):
    rate = 22050
    t = np.arange(rate * 3, dtype=np.float32) / rate
    source = np.column_stack([
        0.2 * np.sin(2 * np.pi * 211 * t),
        0.1 * np.cos(2 * np.pi * 377 * t),
        0.3 * np.sin(2 * np.pi * 89 * t),
    ]).astype(np.float32)
    path = tmp_path / "multichannel.wav"
    sf.write(path, source, rate, subtype="FLOAT")
    stems = DemucsSeparator().separate(path, source.mean(axis=1), rate)
    expected = source.mean(axis=1)
    np.testing.assert_array_equal(model.calls[0][0][0], expected)
    np.testing.assert_array_equal(model.calls[0][0][1], expected)
    assert stems["drums"].shape == expected.shape
    np.testing.assert_allclose(
        stems["drums"], resample_poly(resample_poly(expected, 2, 1), 1, 2), atol=1e-7,
    )


def test_rejects_nonfinite_source(tmp_path, model):
    path = tmp_path / "invalid.wav"
    sf.write(path, np.full(10, np.nan), 22050, subtype="FLOAT")
    with pytest.raises(ValueError, match="non-finite"):
        DemucsSeparator().separate(path, np.zeros(10), 22050)


def test_missing_dependency_is_actionable(monkeypatch):
    monkeypatch.setitem(sys.modules, "demucs", None)
    monkeypatch.setitem(sys.modules, "demucs.api", None)
    monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))
    with pytest.raises(RuntimeError, match="optional demucs 4.1.0"):
        DemucsSeparator()


def test_model_load_failure_is_actionable(monkeypatch, model):
    def fail(**kwargs):
        raise OSError("checkpoint inaccessible")

    monkeypatch.setattr(sys.modules["demucs.api"], "Separator", fail)
    with pytest.raises(RuntimeError, match="checkpoint.*network.*cache.*device") as exc:
        DemucsSeparator()
    assert isinstance(exc.value.__cause__, OSError)
