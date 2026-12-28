"""Exhaustive, rights-aware whole-song similarity ranking.

Each component is cosine mapped to [0, 1] by (cosine + 1) / 2.
The score is the weighted mean over comparable components; coverage is their
weight divided by the weight of available selected reference components.
Neither value is a calibrated probability of liking a track.
"""
from __future__ import annotations

from collections.abc import Iterable
import math
from typing import TYPE_CHECKING

from sonaris.domain import ASPECTS, TOP_RESULTS, Analysis, Candidate, SearchHit, SearchOptions
from sonaris.fingerprint import same_recording

if TYPE_CHECKING:
    from sonaris.calibration import Calibrator


def _usable(feature):
    if feature is None or feature.state != "ready" or not feature.vector:
        return False
    return all(math.isfinite(x) for x in feature.vector) and any(feature.vector)


def _matches(candidate: Candidate, filters: dict) -> bool:
    for key, value in filters.items():
        if key == "exclude_same_recording":
            # Exact reference content is always excluded, regardless of this flag.
            continue
        if key in {"title", "artist", "track_id", "sha256"}:
            if getattr(candidate, key) != value:
                return False
        elif key == "duration_s":
            if candidate.analysis.duration_s != value:
                return False
        elif key in {"tempo_min", "tempo_max"}:
            feature = candidate.analysis.features.get("rhythm")
            tempo = feature.descriptors.get("tempo_bpm") if feature else None
            if not isinstance(tempo, (int, float)) or not math.isfinite(tempo):
                return False
            if key == "tempo_min" and tempo < value or key == "tempo_max" and tempo > value:
                return False
        elif key == "instrumental_only":
            # Missing/failed vocal extraction is not evidence of an instrumental.
            if value:
                vocals = candidate.analysis.features.get("vocals")
                if vocals is None or vocals.descriptors.get("presence") != "absent":
                    return False
    return True


def rank(
    reference: Analysis,
    candidates: Iterable[Candidate],
    options: SearchOptions,
    *,
    exclude_sha256: str | None = None,
    exclude_track_id: str | None = None,
    calibrator: Calibrator | None = None,
) -> list[SearchHit]:
    """Return up to five distinct permitted candidates, scored exhaustively.

    Filters are exact title/artist/track_id/sha256/duration_s, tempo_min,
    tempo_max, instrumental_only and exclude_same_recording. Instrumental-only
    requires an explicit vocal descriptor ``presence=\"absent\"``; unavailable
    extraction alone is not evidence. Missing filter evidence fails the
    corresponding constraint. Reference bytes are always excluded, even if
    exclude_same_recording is false.
    """
    aspects = options.aspects
    if not aspects or len(set(aspects)) != len(aspects) or any(a not in ASPECTS for a in aspects):
        raise ValueError("Select one or more distinct known aspects")
    supplied = options.weights
    if supplied is not None and any(a not in aspects for a in supplied):
        raise ValueError("Weights must refer to selected aspects")
    weights = {a: (1.0 if supplied is None else supplied.get(a, 0.0)) for a in aspects}
    if any(isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(w) or w < 0 for w in weights.values()):
        raise ValueError("Aspect weights must be finite nonnegative numbers")
    if not any(weights.values()):
        raise ValueError("At least one aspect weight must be positive")
    filters = options.filters or {}
    valid_filters = {"title", "artist", "track_id", "sha256", "duration_s", "tempo_min", "tempo_max", "instrumental_only", "exclude_same_recording"}
    if set(filters) - valid_filters:
        raise ValueError("Unknown metadata filter")
    for key, value in filters.items():
        if key in {"instrumental_only", "exclude_same_recording"} and not isinstance(value, bool):
            raise ValueError(f"{key} must be a boolean")
        if key in {"tempo_min", "tempo_max", "duration_s"} and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
            raise ValueError(f"{key} must be a finite number")
        if key in {"title", "artist", "track_id", "sha256"} and not isinstance(value, str):
            raise ValueError(f"{key} must be a string")
    if "tempo_min" in filters and "tempo_max" in filters and filters["tempo_min"] > filters["tempo_max"]:
        raise ValueError("tempo_min must not exceed tempo_max")

    active = {a: reference.features[a] for a in aspects if weights[a] > 0 and _usable(reference.features.get(a))}
    if not active:
        reasons = [
            f"{aspect}: {item.descriptors['reason']}"
            for aspect in aspects
            if weights[aspect] > 0
            and (item := reference.features.get(aspect)) is not None
            and isinstance(item.descriptors.get("reason"), str)
        ]
        detail = f" ({'; '.join(reasons)})" if reasons else ""
        raise ValueError(f"Reference has no available selected aspect with positive weight{detail}")
    # Scale weights to avoid overflow without changing ratios.
    scale = max(weights[a] for a in active)
    total_weight = math.fsum(weights[a] / scale for a in active)
    if calibrator is not None:
        if calibrator.analysis_version != reference.version:
            raise ValueError("calibrator analysis version differs from the reference")
        for aspect, feature in active.items():
            entry = calibrator.aspects[aspect]
            if entry["active"] and entry["feature_version"] != feature.version:
                raise ValueError(f"calibrator feature version differs for {aspect}")
    scored = []
    for candidate in candidates:
        rights = candidate.rights
        if not (rights.catalogue_storage and rights.catalogue_analysis and rights.recommendation_visibility):
            continue
        if candidate.track_id == exclude_track_id or candidate.sha256 in {reference.sha256, exclude_sha256}:
            continue
        if candidate.analysis.version != reference.version or not _matches(candidate, filters):
            continue
        if same_recording(reference.recording_fingerprint, candidate.analysis.recording_fingerprint):
            continue
        scores = {}
        for aspect, ref in active.items():
            if aspect == "lyrics" and not rights.lyrics_analysis:
                continue
            feature = candidate.analysis.features.get(aspect)
            if not _usable(feature) or feature.version != ref.version or len(feature.vector) != len(ref.vector):
                continue
            # Normalize first so large but finite vector coordinates cannot overflow.
            rscale = max(map(abs, ref.vector))
            cscale = max(map(abs, feature.vector))
            rv = tuple(x / rscale for x in ref.vector)
            cv = tuple(x / cscale for x in feature.vector)
            rn = math.hypot(*rv)
            cn = math.hypot(*cv)
            cosine = math.fsum((x / rn) * (y / cn) for x, y in zip(rv, cv))
            raw_score = (max(-1.0, min(1.0, cosine)) + 1.0) / 2.0
            scores[aspect] = calibrator.score(aspect, raw_score) if calibrator else raw_score
        if not scores:
            continue
        candidate_scale = max(weights[a] for a in scores)
        comparable_weight = math.fsum(weights[a] / candidate_scale for a in scores)
        score = math.fsum((weights[a] / candidate_scale) * s for a, s in scores.items()) / comparable_weight
        coverage = math.fsum(weights[a] / scale for a in scores) / total_weight
        scored.append((score, candidate, coverage, scores))
    scored.sort(key=lambda row: (-row[0], row[1].track_id))
    seen = set()
    fingerprints = []
    hits = []
    for score, candidate, coverage, scores in scored:
        fingerprint = candidate.analysis.recording_fingerprint
        if candidate.sha256 in seen or any(same_recording(fingerprint, accepted) for accepted in fingerprints):
            continue
        seen.add(candidate.sha256)
        if fingerprint is not None:
            fingerprints.append(fingerprint)
        hits.append(SearchHit(track_id=candidate.track_id, title=candidate.title, artist=candidate.artist, score=score, coverage=coverage, aspects=scores, rank=len(hits) + 1))
        if len(hits) == TOP_RESULTS:
            break
    return hits
