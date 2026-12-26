"""Deterministic, whole-recording DSP features; chroma and pitch are mix proxies."""
from __future__ import annotations

import hashlib
import re

import numpy as np
from scipy.signal import fftconvolve, stft

from .domain import ANALYSIS_VERSION, AspectFeature


def unavailable(aspect: str, state: str, reason: str, quality: tuple[str, ...] = ()) -> AspectFeature:
    return AspectFeature(aspect, state, None, {"reason": reason}, ANALYSIS_VERSION, quality)


def feature(aspect: str, values: np.ndarray | list[float], descriptors: dict[str, float | str], quality: tuple[str, ...] = ()) -> AspectFeature:
    vector = np.asarray(values, dtype=np.float64).ravel()
    norm = float(np.linalg.norm(vector))
    if not np.isfinite(vector).all() or not np.isfinite(norm) or norm < 1e-12:
        return unavailable(aspect, "low_confidence", "insufficient measurable variation", quality)
    return AspectFeature(aspect, "ready", tuple(float(x) for x in vector / norm), descriptors, ANALYSIS_VERSION, quality)


def lyrics_feature(text: str | None) -> AspectFeature:
    if not text or not text.strip():
        return unavailable("lyrics", "missing_input", "authorized lyrics not supplied")
    words = re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE)
    if not words:
        return unavailable("lyrics", "low_confidence", "lyrics contain no words")
    bins = np.zeros(64, dtype=np.float64)
    for word in words:
        digest = hashlib.blake2b(word.encode("utf-8"), digest_size=8, person=b"sonaris1").digest()
        bins[int.from_bytes(digest, "big") % len(bins)] += 1
    return feature("lyrics", np.log1p(bins), {"word_count": float(len(words)), "method": "hashed word counts"})


def analyze_signal(samples: np.ndarray, rate: int, quality: tuple[str, ...] = (), *, measured_drums: bool = False) -> dict[str, AspectFeature]:
    # A fixed frame grid pools over the entire recording, not exposed sections.
    frequencies, times, spectrum = stft(samples, fs=rate, nperseg=1024, noverlap=512, boundary=None, padded=False)
    magnitude = np.abs(spectrum).astype(np.float64)
    power = magnitude ** 2
    frame_power = power.sum(axis=0)
    total = float(frame_power.sum())
    if total < 1e-16:
        return {name: unavailable(name, "low_confidence", "insufficient signal", quality) for name in ("rhythm", "drums", "bass", "melody", "harmony", "production", "structure", "overall")}
    frame_rms = np.sqrt(np.maximum(frame_power, 0))
    centroid = (frequencies[:, None] * power).sum(axis=0) / np.maximum(frame_power, 1e-20)
    spread = np.sqrt((((frequencies[:, None] - centroid) ** 2) * power).sum(axis=0) / np.maximum(frame_power, 1e-20))
    bands = np.array([power[(frequencies >= lo) & (frequencies < hi)].sum() / total for lo, hi in zip([0, 100, 250, 500, 1000, 2000, 4000], [100, 250, 500, 1000, 2000, 4000, rate / 2 + 1])])
    rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    peak = float(np.max(np.abs(samples)))
    crossing = float(np.mean(np.signbit(samples[1:]) != np.signbit(samples[:-1])))
    production_values = np.r_[bands, np.mean(centroid) / (rate / 2), np.mean(spread) / (rate / 2), crossing, np.clip(rms, 0, 1), np.clip(peak, 0, 1), np.std(frame_rms) / max(np.mean(frame_rms), 1e-12)]
    production = feature("production", production_values, {"rms": rms, "peak": peak, "spectral_centroid_hz": float(np.mean(centroid)), "method": "mix spectrum and dynamics"}, quality)

    # Positive spectral flux and autocorrelation are pooled over the whole song.
    flux = np.maximum(np.diff(magnitude, axis=1), 0).sum(axis=0)
    flux -= flux.min()
    hop_rate = rate / 512
    centered = flux - flux.mean()
    correlation = fftconvolve(centered, centered[::-1], mode="full")[len(centered) - 1:]
    zero = max(float(correlation[0]), 1e-20)
    lags = np.arange(max(1, int(hop_rate * 60 / 240)), min(len(correlation), int(hop_rate * 60 / 40) + 1))
    periodicity = np.maximum(correlation[lags] / zero, 0)
    tempo = float(60 * hop_rate / lags[np.argmax(periodicity)]) if len(lags) else 0.0
    # Fixed log-tempo histogram, robust to different recording lengths.
    tempo_bins = np.zeros(16)
    if len(lags):
        bpm = 60 * hop_rate / lags
        indices = np.clip(((np.log2(bpm / 40) / np.log2(6)) * 16).astype(int), 0, 15)
        for index in range(16):
            selected = periodicity[indices == index]
            tempo_bins[index] = selected.max() if len(selected) else 0
    rhythm = feature("rhythm", np.r_[tempo_bins, np.mean(flux), np.std(flux), np.mean(flux > flux.mean() + flux.std())], {"tempo_bpm": tempo, "periodicity": float(periodicity.max()) if len(lags) else 0.0, "method": "spectral flux autocorrelation"}, quality)

    # Drum onset patterns are only meaningful here on a supplied drum stem.
    drums = None
    if measured_drums:
        flux_mean = float(np.mean(flux))
        transient_threshold = flux_mean + 2 * float(np.std(flux))
        transients = flux > transient_threshold
        if flux_mean > 1e-8 and np.count_nonzero(transients) >= 2 and float(np.max(flux)) > 3 * flux_mean:
            onset_bands = []
            for lo, hi in zip([35, 100, 250, 500, 1000, 2000, 4000], [100, 250, 500, 1000, 2000, 4000, rate / 2 + 1]):
                band_flux = np.maximum(np.diff(magnitude[(frequencies >= lo) & (frequencies < hi)], axis=1), 0).sum(axis=0)
                onset_bands.append(float(band_flux[transients].sum()))
            onset_bands = np.asarray(onset_bands)
            onset_bands /= max(float(onset_bands.sum()), 1e-20)
            drums = feature("drums", np.r_[tempo_bins, onset_bands, np.mean(transients), np.std(flux) / flux_mean], {"method": "stem percussive onset and band pattern", "transient_density": float(np.mean(transients))}, quality)
        else:
            drums = unavailable("drums", "low_confidence", "insufficient distinct transients in drum stem", quality)

    # Low-frequency energy is a mix proxy, not evidence that bass is present.
    proxy_quality = quality + ("mix_proxy",)
    low_mask = (frequencies >= 35) & (frequencies < 250)
    low_power = power[low_mask]
    low_total = float(low_power.sum())
    low_share = low_total / total
    if low_total > 1e-12 and low_share >= 0.05 and rms >= 1e-5:
        low_spectrum = low_power.sum(axis=1) / low_total
        low_envelope = low_power.sum(axis=0)
        low_mean = max(float(low_envelope.mean()), 1e-20)
        low_onset = np.maximum(np.diff(low_envelope), 0)
        bass = feature("bass", np.r_[low_spectrum, low_share, np.std(low_envelope) / low_mean, np.mean(low_onset) / low_mean], {"method": "mix low-band spectrum and onset proxy; not isolated bass", "low_band_energy_fraction": low_share}, proxy_quality)
    else:
        bass = unavailable("bass", "low_confidence", "insufficient low-band energy for mix proxy", proxy_quality)

    # Chroma on the mix is harmonic energy, not an isolated instrument or key estimate.
    valid = frequencies >= 55
    midi = np.rint(69 + 12 * np.log2(frequencies[valid] / 440)).astype(int)
    chroma = np.bincount(midi % 12, weights=power[valid].sum(axis=1), minlength=12)
    chroma /= max(chroma.sum(), 1e-20)
    harmony = feature("harmony", chroma, {"method": "mix pitch-class energy proxy"}, quality + ("mix_proxy",))
    dominant = np.argmax(power[valid], axis=0)
    dominant_chroma = np.bincount(midi[dominant] % 12, weights=frame_power, minlength=12)
    dominant_chroma /= max(dominant_chroma.sum(), 1e-20)
    melody = feature("melody", np.r_[dominant_chroma, np.mean(centroid) / (rate / 2), np.std(centroid) / (rate / 2)], {"method": "dominant mix frequency proxy, not isolated melody"}, quality + ("mix_proxy",))

    # Equal-time coarse energy/spectral summaries capture whole-song shape.
    sections = np.array_split(np.arange(len(times)), 8)
    energy_shape = np.array([np.mean(frame_rms[s]) if len(s) else 0 for s in sections])
    energy_shape /= max(float(np.mean(energy_shape)), 1e-20)
    centroid_shape = np.array([np.mean(centroid[s]) / (rate / 2) if len(s) else 0 for s in sections])
    structure = feature("structure", np.r_[energy_shape, centroid_shape], {"method": "coarse pooled dynamics and spectrum"}, quality)
    overall = feature("overall", np.r_[bands, chroma, tempo_bins, energy_shape, centroid_shape, production_values[7:]], {"method": "pooled mix DSP"}, quality)
    result = {f.aspect: f for f in (rhythm, bass, melody, harmony, production, structure, overall)}
    if drums is not None:
        result["drums"] = drums
    return result
