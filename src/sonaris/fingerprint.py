"""Compact, time-local fingerprints for conservative recording identity checks.

The fingerprints contain spectral *changes*, not audio or pooled music features.
They are intended for finding a short, unmodified excerpt within a longer file;
they do not identify covers, remixes, or recordings with changed playback speed.
"""

from __future__ import annotations

import base64
import binascii
from collections import Counter, defaultdict

import numpy as np
from scipy import signal

_VERSION = "sf1:"
_RATE = 22050
_WINDOW = 4096
_HOP = 1024
_BANDS = 33
_LAG = 4
_MIN_FRAMES = 64  # approximately three seconds of overlapping, active audio
_MAX_FRAMES = 100_000  # over an hour at the analysis hop
_CHUNK = 512


def fingerprint_samples(samples: np.ndarray, sample_rate: int) -> str | None:
    """Extract a versioned fingerprint from mono audio, or None for inadequate signal.

    Log-frequency band contrasts are differentiated in time and binarized. This
    removes overall gain and retains local spectral evolution. Chunking bounds the
    temporary FFT memory even for long recordings.
    """
    samples = np.asarray(samples)
    if samples.ndim != 1 or sample_rate != _RATE or len(samples) < _WINDOW:
        return None
    frame_count = 1 + (len(samples) - _WINDOW) // _HOP
    if frame_count > _MAX_FRAMES + 1:
        return None

    # Keep every band nonempty, including the narrow low-frequency bands.
    edges = np.unique(np.rint(np.geomspace(150, 8000, _BANDS + 1) * _WINDOW / _RATE).astype(int))
    if len(edges) != _BANDS + 1:
        raise RuntimeError("invalid fingerprint frequency bands")
    window = signal.windows.hann(_WINDOW, sym=False).astype(np.float32)
    weights = (np.uint32(1) << np.arange(_BANDS - 1, dtype=np.uint32))
    words = np.zeros(max(0, frame_count - _LAG), dtype="<u4")
    previous = None
    previous_active = None
    for start in range(0, frame_count, _CHUNK):
        count = min(_CHUNK, frame_count - start)
        segment = samples[start * _HOP : (start + count - 1) * _HOP + _WINDOW]
        frames = np.lib.stride_tricks.sliding_window_view(segment, _WINDOW)[::_HOP]
        frames = np.asarray(frames, dtype=np.float32)
        if not np.isfinite(frames).all():
            return None
        active = np.mean(frames * frames, axis=1) > 1e-10
        spectrum = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
        band_energy = np.add.reduceat(spectrum[:, : edges[-1]], edges[:-1], axis=1)
        contrast = np.diff(np.log(band_energy + 1e-20), axis=1)
        if previous is not None:
            contrast = np.vstack((previous, contrast))
            active = np.r_[previous_active, active]
        changes = contrast[_LAG:] - contrast[:-_LAG]
        packed = np.sum((changes > 0).astype(np.uint32) * weights, axis=1, dtype=np.uint32)
        packed[~(active[:-_LAG] & active[_LAG:])] = 0
        destination = max(0, start - _LAG)
        words[destination : destination + len(packed)] = packed
        previous = contrast[-_LAG:]
        previous_active = active[-_LAG:]

    valid = words[words != 0]
    if len(valid) < _MIN_FRAMES or len(np.unique(valid)) < 32:
        return None
    return _VERSION + base64.b64encode(words.tobytes()).decode("ascii")


def _decode(value: str | None) -> np.ndarray | None:
    if not isinstance(value, str) or not value.startswith(_VERSION):
        return None
    encoded = value[len(_VERSION) :]
    if len(encoded) > ((_MAX_FRAMES * 4 + 2) // 3) * 4:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) % 4 or not _MIN_FRAMES * 4 <= len(raw) <= _MAX_FRAMES * 4:
        return None
    words = np.frombuffer(raw, dtype="<u4")
    valid = words[words != 0]
    if len(valid) < _MIN_FRAMES or len(np.unique(valid)) < 32:
        return None
    return words


def same_recording(reference: str | None, candidate: str | None) -> bool:
    """Return whether two fingerprints contain a strongly aligned shared passage.

    Exact 8-bit subword matches vote for offsets; full 32-bit Hamming scores
    validate candidates. Requiring three seconds and a high proportion of close
    frames makes common instrumentation alone insufficient.
    """
    first = _decode(reference)
    second = _decode(candidate)
    if first is None or second is None:
        return False
    if len(first) < len(second):
        first, second = second, first

    # Ignore ubiquitous subwords; these are uninformative and would otherwise
    # cause quadratic work for low-complexity material.
    votes: Counter[int] = Counter()
    for shift in (0, 8, 16, 24):
        index: dict[int, list[int]] = defaultdict(list)
        for pos, word in enumerate(first):
            if word:
                index[(int(word) >> shift) & 0xFF].append(pos)
        for pos in range(0, len(second), max(1, len(second) // 256)):
            word = second[pos]
            if not word:
                continue
            hits = index.get((int(word) >> shift) & 0xFF, ())
            if len(hits) <= 1024:
                votes.update(hit - pos for hit in hits)

    # High-quality offsets have many exact byte matches. Limit verification
    # work independently of the duration of the longer recording.
    bitcounts = np.array([i.bit_count() for i in range(256)], dtype=np.uint8)
    for offset, count in votes.most_common(128):
        if count < 4:
            break
        a_start = max(offset, 0)
        b_start = max(-offset, 0)
        length = min(len(first) - a_start, len(second) - b_start)
        if length < _MIN_FRAMES or length < len(second) * 0.8:
            continue
        a = first[a_start : a_start + length]
        b = second[b_start : b_start + length]
        active = (a != 0) & (b != 0)
        if np.count_nonzero(active) < max(_MIN_FRAMES, len(second) * 0.8):
            continue
        xor = np.bitwise_xor(a[active], b[active]).astype("<u4", copy=False)
        distances = bitcounts[xor.view(np.uint8).reshape(-1, 4)].sum(axis=1)
        if (
            np.mean(distances <= 12) >= 0.70
            and np.mean(distances) <= 10
            and all(np.mean(part) <= 11 for part in np.array_split(distances, 4))
        ):
            return True
    return False
