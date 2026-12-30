"""In-memory, aspect-specific approximate nearest-neighbour shortlist."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
import math

import numpy as np
from scipy.spatial import cKDTree

from sonaris.domain import Analysis, AspectFeature, Candidate, SearchOptions


def _normalized(feature: AspectFeature | None) -> np.ndarray | None:
    if feature is None or feature.state != "ready" or not feature.vector:
        return None
    if not all(math.isfinite(value) for value in feature.vector):
        return None
    scale = max(map(abs, feature.vector))
    if not scale:
        return None
    vector = np.array(feature.vector, dtype=float)
    vector /= scale
    vector /= math.hypot(*vector)
    return vector


class ApproximateIndex:
    """Index permitted vectors by analysis version, aspect, feature version and size."""

    def __init__(self, candidates: Iterable[Candidate]):
        buckets = defaultdict(list)
        for candidate in candidates:
            rights = candidate.rights
            if not (rights.catalogue_storage and rights.catalogue_analysis and rights.recommendation_visibility):
                continue
            for aspect, feature in candidate.analysis.features.items():
                if aspect == "lyrics" and not rights.lyrics_analysis:
                    continue
                vector = _normalized(feature)
                if vector is not None:
                    key = (candidate.analysis.version, aspect, feature.version, len(vector))
                    buckets[key].append((candidate.track_id, vector))
        self._buckets = {
            key: (cKDTree(np.asarray([vector for _, vector in entries])),
                  tuple(track_id for track_id, _ in entries))
            for key, entries in buckets.items()
        }
        self.max_k = max((len(ids) for _, ids in self._buckets.values()), default=0)

    def search(self, reference: Analysis, options: SearchOptions, limit: int) -> set[str]:
        """Return the union of per-aspect approximate neighbours as track IDs."""
        if limit <= 0:
            return set()
        result = set()
        for aspect in options.aspects:
            if options.weights is not None and options.weights.get(aspect, 0.0) <= 0:
                continue
            feature = reference.features.get(aspect)
            vector = _normalized(feature)
            if vector is None:
                continue
            bucket = self._buckets.get((reference.version, aspect, feature.version, len(vector)))
            if bucket is None:
                continue
            tree, ids = bucket
            _, indices = tree.query(vector, k=min(limit, len(ids)), eps=0.1)
            result.update(ids[int(index)] for index in np.atleast_1d(indices))
        return result
