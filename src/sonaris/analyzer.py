"""Shared whole-song analyzer for authorized catalogue and transient query audio."""
from __future__ import annotations

import os
from pathlib import Path

from .audio import MAX_BYTES, decode
from .domain import ANALYSIS_VERSION, ASPECTS, Analysis
from .features import analyze_signal, lyrics_feature, unavailable
from .fingerprint import fingerprint_samples
from .separation import Separator, stem_features


class Analyzer:
    def __init__(self, *, separator: Separator | None = None, max_duration_s: float | None = None, max_bytes: int = MAX_BYTES):
        self.separator = separator
        self.max_duration_s = max_duration_s if max_duration_s is not None else float(os.environ.get("SONARIS_MAX_DURATION_SECONDS", "900"))
        self.max_bytes = max_bytes
        if self.max_duration_s <= 0 or self.max_bytes <= 0:
            raise ValueError("Audio limits must be positive")

    def analyze(self, path: Path, *, lyrics: str | None = None) -> Analysis:
        audio = decode(path, max_duration_s=self.max_duration_s, max_bytes=self.max_bytes)
        features = {"lyrics": lyrics_feature(lyrics)}
        if "silent" in audio.quality or "too_short" in audio.quality:
            reason = "silent audio" if "silent" in audio.quality else "audio is too short for reliable analysis"
            features.update({name: unavailable(name, "low_confidence", reason, audio.quality) for name in ASPECTS if name != "lyrics"})
        else:
            features.update(analyze_signal(audio.samples, audio.sample_rate, audio.quality))
            features.update(stem_features(path, audio.samples, audio.sample_rate, self.separator, audio.quality, features))
        fingerprint = fingerprint_samples(audio.samples, audio.sample_rate)
        return Analysis(audio.sha256, audio.duration_s, ANALYSIS_VERSION,
                        {name: features[name] for name in ASPECTS}, fingerprint)
