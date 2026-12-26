"""Bounded, in-memory decoding of local audio; no intermediate audio files."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from math import gcd

SAMPLE_RATE = 22050
MAX_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class DecodedAudio:
    samples: np.ndarray
    sample_rate: int
    duration_s: float
    sha256: str
    quality: tuple[str, ...]


def decode(path: Path, *, max_duration_s: float = 900, max_bytes: int = MAX_BYTES) -> DecodedAudio:
    path = Path(path)
    size = path.stat().st_size
    if not size or size > max_bytes:
        raise ValueError("Audio file is empty or exceeds the size limit")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    try:
        with sf.SoundFile(path) as source:
            if source.format not in {"WAV", "FLAC", "OGG"}:
                raise ValueError("Unsupported audio format; expected WAV, FLAC or OGG")
            if source.samplerate <= 0 or source.samplerate > 192000 or not 1 <= source.channels <= 8:
                raise ValueError("Unsupported audio sample rate or channel count")
            duration = source.frames / source.samplerate
            if duration <= 0 or duration > max_duration_s:
                raise ValueError("Audio duration is empty or exceeds the duration limit")
            parts = []
            peak = 0.0
            clipped = 0
            sample_count = 0
            divisor = gcd(source.samplerate, SAMPLE_RATE)
            for block in source.blocks(blocksize=source.samplerate * 2, dtype="float32", always_2d=True):
                if not np.isfinite(block).all():
                    raise ValueError("Audio contains non-finite samples")
                peak = max(peak, float(np.max(np.abs(block))))
                clipped += int(np.count_nonzero(np.abs(block) >= 0.999))
                sample_count += block.size
                mono = block.mean(axis=1)
                if source.samplerate != SAMPLE_RATE:
                    mono = resample_poly(mono, SAMPLE_RATE // divisor, source.samplerate // divisor)
                parts.append(mono.astype(np.float32, copy=False))
            if not parts:
                raise ValueError("Audio contains no samples")
    except (RuntimeError, sf.LibsndfileError) as exc:
        raise ValueError("Unable to decode audio file") from exc
    samples = np.concatenate(parts)
    rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    quality = []
    if duration < 2:
        quality.append("too_short")
    if rms < 1e-5:
        quality.append("silent")
    if clipped / sample_count > 0.01:
        quality.append("clipping")
    if peak > 1.0:
        quality.append("above_full_scale")
    return DecodedAudio(samples, SAMPLE_RATE, duration, digest.hexdigest(), tuple(quality))
