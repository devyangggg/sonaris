import io

import numpy as np
import pytest
import soundfile as sf
from scipy import signal

from sonaris.fingerprint import fingerprint_samples, same_recording


RATE = 22050


def _recording(seed: int, seconds: int = 20) -> np.ndarray:
    """Independent synthetic performances with the same spectral palette."""
    rng = np.random.default_rng(seed)
    size = seconds * RATE
    t = np.arange(size) / RATE
    result = np.zeros(size)
    for frequency in (240, 390, 610, 970, 1550, 2470, 3900):
        # Irregular, independent note envelopes and frequency modulation.
        controls = rng.uniform(0.02, 1, seconds * 5 + 1)
        envelope = np.interp(t, np.arange(len(controls)) / 5, controls)
        phase = rng.uniform(0, 2 * np.pi)
        vibrato = rng.uniform(1.5, 5)
        result += envelope * np.sin(2 * np.pi * frequency * t + phase + vibrato * np.sin(t))
    result += rng.normal(0, 0.06, size)
    return (result / 10).astype(np.float32)


def _fingerprint(samples):
    value = fingerprint_samples(samples, RATE)
    assert value is not None
    return value


@pytest.fixture(scope="module")
def recording():
    return _recording(42)


@pytest.mark.parametrize("offset", [0, 7 * RATE + 371, 15 * RATE])
def test_matches_excerpt_at_arbitrary_offsets(recording, offset):
    full = _fingerprint(recording)
    excerpt = _fingerprint(recording[offset : offset + 5 * RATE])
    assert same_recording(full, excerpt)
    assert same_recording(excerpt, full)


@pytest.mark.parametrize(("format", "subtype"), [("OGG", "VORBIS"), ("FLAC", "PCM_16"), ("WAV", "PCM_16")])
def test_gain_and_codec(recording, format, subtype):
    clip = recording[6 * RATE + 453 : 11 * RATE + 453] * 0.37
    buffer = io.BytesIO()
    sf.write(buffer, clip, RATE, format=format, subtype=subtype)
    buffer.seek(0)
    decoded, rate = sf.read(buffer, dtype="float32")
    assert rate == RATE
    assert same_recording(_fingerprint(recording), _fingerprint(decoded))


def test_rejects_similar_but_independent_and_changed_tempo(recording):
    full = _fingerprint(recording)
    independent = _fingerprint(_recording(43)[5 * RATE : 10 * RATE])
    sped_up = signal.resample_poly(recording[5 * RATE : 11 * RATE], 100, 103)[: 5 * RATE]
    assert not same_recording(full, independent)
    assert not same_recording(full, _fingerprint(sped_up))


def test_insufficient_signal_and_malformed_identifiers(recording):
    assert fingerprint_samples(np.zeros(10 * RATE), RATE) is None
    assert fingerprint_samples(recording[: RATE], RATE) is None
    assert fingerprint_samples(recording, 44100) is None
    assert fingerprint_samples(np.full(5 * RATE, np.nan), RATE) is None
    fingerprint = _fingerprint(recording)
    for malformed in (
        None,
        "",
        "sf2:AAAA",
        "sf1:!!!!",
        "sf1:AAAA",
        "sf1:" + "A" * 600000,
        "sf1:" + "////" * 100,
    ):
        assert not same_recording(fingerprint, malformed)
        assert not same_recording(malformed, fingerprint)
