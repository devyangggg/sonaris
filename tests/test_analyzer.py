import math

import numpy as np
import pytest
import soundfile as sf
from scipy.signal import butter, sosfilt

from sonaris.analyzer import Analyzer
from sonaris.domain import ANALYSIS_VERSION, ASPECTS, Candidate, Permissions, SearchOptions
from sonaris.retrieval import rank


def save(path, signal, rate=22050):
    sf.write(path, signal, rate, subtype="FLOAT")
    return path


def test_repeat_analysis_and_fixed_finite_features(tmp_path):
    rng = np.random.default_rng(8)
    samples = rng.normal(0, 0.02, 22050 * 3).astype("float32")
    samples[::5512] += 0.3
    path = save(tmp_path / "noise.wav", samples)
    analyzer = Analyzer()
    first = analyzer.analyze(path)
    assert first == analyzer.analyze(path)
    assert first.version == ANALYSIS_VERSION
    assert set(first.features) == set(ASPECTS)
    for name in ("rhythm", "melody", "harmony", "production", "structure", "overall"):
        item = first.features[name]
        assert item.state == "ready" and item.version == ANALYSIS_VERSION
        assert item.vector and all(math.isfinite(x) for x in item.vector)
        assert math.isclose(sum(x * x for x in item.vector), 1.0)
    for name in ("drums", "vocals", "lyrics"):
        assert first.features[name].state == "missing_input"
        assert first.features[name].vector is None
    assert first.features["bass"].state in ("ready", "low_confidence")
    assert "mix_proxy" in first.features["bass"].quality
    other = save(tmp_path / "other.wav", rng.normal(0, 0.03, 22050 * 4).astype("float32"))
    second = analyzer.analyze(other)
    for name in ("rhythm", "melody", "harmony", "production", "structure", "overall"):
        assert len(first.features[name].vector) == len(second.features[name].vector)


def test_fingerprint_uses_decoded_audio_without_separator(tmp_path):
    rng = np.random.default_rng(938)
    samples = rng.normal(0, .1, 22050 * 5).astype("float32")
    result = Analyzer().analyze(save(tmp_path / "fingerprint.wav", samples))
    assert result.recording_fingerprint
    assert Analyzer().analyze(save(tmp_path / "silence-fingerprint.wav", np.zeros(22050 * 5))).recording_fingerprint is None
    assert Analyzer().analyze(save(tmp_path / "short-fingerprint.wav", samples[:22050])).recording_fingerprint is None


def test_silence_short_and_lyrics(tmp_path):
    analyzer = Analyzer()
    silence = analyzer.analyze(save(tmp_path / "silence.wav", np.zeros(22050 * 3)), lyrics="Authorized words words")
    assert silence.features["rhythm"].state == "low_confidence"
    assert "silent" in silence.features["rhythm"].quality
    assert silence.features["drums"].state == "low_confidence"
    assert silence.features["lyrics"].state == "ready"
    assert silence.features["lyrics"].descriptors["word_count"] == 3
    short = analyzer.analyze(save(tmp_path / "short.wav", np.full(1000, 0.1)))
    assert short.features["rhythm"].state == "low_confidence"
    assert "too_short" in short.features["rhythm"].quality
    assert short.features["drums"].state == "low_confidence"
    assert short.features["lyrics"].state == "missing_input"


def test_invalid_and_bounded_audio(tmp_path):
    corrupt = tmp_path / "bad.wav"
    corrupt.write_bytes(b"not a sound file")
    with pytest.raises(ValueError, match="decode"):
        Analyzer().analyze(corrupt)
    path = save(tmp_path / "noise.wav", np.ones(22050 * 3) * 0.1)
    with pytest.raises(ValueError, match="duration"):
        Analyzer(max_duration_s=2).analyze(path)
    with pytest.raises(ValueError, match="size"):
        Analyzer(max_bytes=10).analyze(path)


def test_measured_stems_and_absence(tmp_path):
    rng = np.random.default_rng(4)
    samples = rng.normal(0, 0.002, 22050 * 3).astype("float32")
    path = save(tmp_path / "noise.wav", samples)
    drum_stem = np.zeros_like(samples)
    drum_stem[1000::5512] = 0.8

    class Separator:
        def separate(self, source_path, samples, sample_rate):
            assert source_path in (path, tmp_path / "other_stem_mix.wav")
            assert sample_rate == 22050
            return {"drums": drum_stem, "bass": np.zeros_like(samples)}

    analysis = Analyzer(separator=Separator()).analyze(path)
    assert analysis.features["drums"].state == "ready"
    assert "estimated_stem" in analysis.features["drums"].quality
    rights = Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True)
    other = Analyzer(separator=Separator()).analyze(save(tmp_path / "other_stem_mix.wav", samples * 1.1))
    candidate = Candidate("candidate", other.sha256, "noise", "fixture", other, rights)
    assert rank(analysis, [candidate], SearchOptions(aspects=("drums",)))[0].aspects["drums"]
    assert analysis.features["bass"].state == "low_confidence"
    assert analysis.features["vocals"].state == "missing_input"


def test_bass_mix_proxy_is_comparable_in_single_aspect_search(tmp_path):
    aspect = "bass"
    rng = np.random.default_rng(54)
    analyzer = Analyzer()
    recordings = []
    for index in range(2):
        samples = rng.normal(0, 0.002, 22050 * 4)
        noise = rng.normal(0, 0.3, len(samples))
        samples += sosfilt(butter(5, 180, fs=22050, output="sos"), noise)
        recordings.append(analyzer.analyze(save(tmp_path / f"{aspect}{index}.wav", samples)))
    for analysis in recordings:
        item = analysis.features[aspect]
        assert item.state == "ready"
        assert "mix_proxy" in item.quality
        assert "not isolated" in item.descriptors["method"]
        assert item.vector and all(math.isfinite(x) for x in item.vector)
    rights = Permissions(catalogue_storage=True, catalogue_analysis=True, recommendation_visibility=True)
    candidate = Candidate("candidate", recordings[1].sha256, "noise", "fixture", recordings[1], rights)
    hits = rank(recordings[0], [candidate], SearchOptions(aspects=(aspect,)))
    assert len(hits) == 1
    assert aspect in hits[0].aspects
    silent = analyzer.analyze(save(tmp_path / f"{aspect}_silence.wav", np.zeros(22050 * 3)))
    assert silent.features[aspect].vector is None


@pytest.mark.parametrize("signal_kind", ["tone", "clicks"])
def test_drums_require_separated_stem(tmp_path, signal_kind):
    rate = 22050
    samples = np.zeros(rate * 4, dtype=np.float32)
    if signal_kind == "tone":
        t = np.arange(rate // 4) / rate
        tone = (0.4 * np.exp(-12 * t) * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        for start in range(0, len(samples) - len(tone), rate // 2):
            samples[start:start + len(tone)] += tone
    else:
        samples[1000::5500] = 0.8
    path = save(tmp_path / f"{signal_kind}.wav", samples)
    analysis = Analyzer().analyze(path)
    drums = analysis.features["drums"]
    assert drums.state == "missing_input"
    assert drums.vector is None
    assert drums.descriptors["reason"] == "no local separator configured"
    with pytest.raises(ValueError, match="Reference has no available selected aspect"):
        rank(analysis, [], SearchOptions(aspects=("drums",)))

    class MissingDrumsSeparator:
        def separate(self, source_path, samples, sample_rate):
            return {"bass": samples}

    drums = Analyzer(separator=MissingDrumsSeparator()).analyze(path).features["drums"]
    assert drums.state == "missing_input"
    assert drums.vector is None
    assert drums.descriptors["reason"] == "separator did not provide this stem"
