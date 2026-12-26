"""Optional locally supplied separation adapter; never downloads or fabricates stems."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

import numpy as np

from .domain import AspectFeature
from .features import analyze_signal, feature, unavailable


class Separator(Protocol):
    def separate(self, source_path: Path, dsp_samples: np.ndarray, dsp_rate: int) -> Mapping[str, np.ndarray]:
        """Return measured mono arrays named drums, bass and/or vocals."""
        ...


def stem_features(source_path: Path, samples: np.ndarray, sample_rate: int, separator: Separator | None, quality: tuple[str, ...], mix_features: dict[str, AspectFeature]) -> dict[str, AspectFeature]:
    names = ("drums", "bass", "vocals")
    if separator is None:
        return {"drums": unavailable("drums", "missing_input", "no local separator configured", quality), "bass": mix_features["bass"], "vocals": unavailable("vocals", "missing_input", "no local separator configured", quality)}
    stems = separator.separate(source_path, samples, sample_rate)
    mix_rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    result = {}
    for name in names:
        if name not in stems:
            result[name] = unavailable(name, "missing_input", "separator did not provide this stem", quality)
            continue
        stem = np.asarray(stems[name], dtype=np.float32)
        if stem.ndim != 1 or len(stem) != len(samples) or not np.isfinite(stem).all():
            raise ValueError(f"Separator returned an invalid {name} stem")
        stem_rms = float(np.sqrt(np.mean(stem.astype(np.float64) ** 2)))
        # Empirical leakage gate, not proof that an instrument is present or absent.
        if stem_rms < max(1e-5, mix_rms * 0.05):
            result[name] = unavailable(name, "low_confidence", "separated stem has insufficient energy", quality + ("estimated_stem",))
            continue
        measured = analyze_signal(stem, sample_rate, quality + ("estimated_stem",), measured_drums=name == "drums")
        proxy = measured[name if name in ("drums", "bass") else "production"]
        if proxy.vector is None:
            result[name] = unavailable(name, "low_confidence", "stem features could not be measured", quality + ("estimated_stem",))
        else:
            result[name] = feature(name, proxy.vector, {"method": "separated stem DSP proxy", "stem_rms": stem_rms}, quality + ("estimated_stem",))
    return result
