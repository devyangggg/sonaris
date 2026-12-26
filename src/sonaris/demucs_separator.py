"""Local, in-memory Demucs separation of the original audio channels."""
from __future__ import annotations

from math import gcd
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


class DemucsSeparator:
    def __init__(self, device: str = "cpu"):
        try:
            import torch
            from demucs.api import Separator
        except ImportError as exc:
            raise RuntimeError(
                "Demucs separation requires the optional demucs 4.1.0 and torch dependencies"
            ) from exc
        self._torch = torch
        try:
            self._separator = Separator(
                model="hf://adefossez/htdemucs", device=device, shifts=0,
                split=True, jobs=0, progress=False,
            )
        except Exception as exc:
            raise RuntimeError(
                "Unable to load the Demucs htdemucs checkpoint; check network access, "
                "the Hugging Face cache, and the configured device"
            ) from exc

    def separate(
        self, source_path: Path, dsp_samples: np.ndarray, dsp_rate: int,
    ) -> dict[str, np.ndarray]:
        # Process bounded 30-second segments rather than holding all stereo stems for a song.
        # Segment lengths are integral seconds, so their resampling boundaries align.
        stems: dict[str, np.ndarray] = {}
        offset = 0
        with sf.SoundFile(source_path) as source:
            for block in source.blocks(
                blocksize=source.samplerate * 30, dtype="float32", always_2d=True,
            ):
                if not np.isfinite(block).all():
                    raise ValueError("Audio contains non-finite samples")
                if source.channels != 2:
                    if source.channels > 2:
                        block = block.mean(axis=1, keepdims=True)
                    block = np.repeat(block, 2, axis=1)
                _, separated = self._separator.separate_tensor(
                    self._torch.from_numpy(block.T), source.samplerate,
                )
                names = set(separated) & {"drums", "bass", "vocals"}
                if offset and names != stems.keys():
                    raise ValueError("Demucs returned inconsistent stems across segments")
                count = min(
                    (len(block) * dsp_rate + source.samplerate - 1) // source.samplerate,
                    len(dsp_samples) - offset,
                )
                for name in names:
                    wave = separated[name].detach().cpu().numpy()
                    if wave.ndim != 2 or wave.shape[0] != 2 or not np.isfinite(wave).all():
                        raise ValueError(f"Demucs returned an invalid {name} stem")
                    mono = wave.mean(axis=0)
                    model_rate = self._separator.samplerate
                    if model_rate != dsp_rate:
                        divisor = gcd(model_rate, dsp_rate)
                        mono = resample_poly(mono, dsp_rate // divisor, model_rate // divisor)
                    if len(mono) < count:
                        # Model resampling can round the final segment down by one sample.
                        if count - len(mono) > 1:
                            raise ValueError(f"Demucs returned a truncated {name} stem")
                        mono = np.pad(mono, (0, count - len(mono)))
                    if name not in stems:
                        stems[name] = np.zeros(len(dsp_samples), dtype=np.float32)
                    stems[name][offset:offset + count] = mono[:count]
                offset += count
        return stems
