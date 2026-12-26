"""Frozen, rights-aware offline evaluation inputs and top-five metrics.

Manifests carry identifiers and permission snapshots, never audio or feature vectors.
The caller is responsible for supplying current verified rights at freeze time.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .domain import ASPECTS, TOP_RESULTS, Permissions


@dataclass(frozen=True)
class ManifestItem:
    track_id: str
    recording_id: str
    artist_id: str
    sha256: str
    permissions: Permissions
    rights_verified: bool
    split: str = ""


@dataclass(frozen=True)
class Manifest:
    version: str
    seed: str
    items: tuple[ManifestItem, ...]

    def save(self, path: str | Path) -> None:
        """Create a manifest exclusively, so an existing frozen set is not overwritten."""
        with Path(path).open("x", encoding="utf-8") as stream:
            json.dump(asdict(self), stream, sort_keys=True, indent=2)
            stream.write("\n")

    @classmethod
    def load(cls, path: str | Path) -> Manifest:
        with Path(path).open(encoding="utf-8") as stream:
            data = json.load(stream)
        if data["version"] != "sonaris-manifest-v1":
            raise ValueError("unsupported manifest version")
        items = tuple(ManifestItem(**{**item, "permissions": Permissions(**item["permissions"])})
                      for item in data["items"])
        _validate_items(items)
        if any(item.split not in {"train", "validation", "test"} for item in items):
            raise ValueError("invalid manifest split")
        _validate_leakage(items)
        if any(not _eligible(item) or (item.split == "train" and not item.permissions.model_training)
               for item in items):
            raise ValueError("manifest contains an ineligible item")
        return cls(data["version"], data["seed"], items)


def _eligible(item: ManifestItem) -> bool:
    p = item.permissions
    return item.rights_verified and p.catalogue_storage and p.catalogue_analysis and p.recommendation_visibility


def _validate_items(items: Sequence[ManifestItem]) -> None:
    if len({item.track_id for item in items}) != len(items):
        raise ValueError("duplicate track ID")
    if any(not all((item.track_id, item.recording_id, item.artist_id, item.sha256)) for item in items):
        raise ValueError("track, recording, artist and hash identifiers are required")


def _validate_leakage(items: Sequence[ManifestItem]) -> None:
    for field in ("recording_id", "artist_id", "sha256"):
        seen: dict[str, str] = {}
        for item in items:
            value = getattr(item, field)
            if value in seen and seen[value] != item.split:
                raise ValueError(f"{field} leaks across splits")
            seen[value] = item.split


def freeze_manifest(items: Iterable[ManifestItem], *, seed: str = "0",
                    train_fraction: float = 0.7, validation_fraction: float = 0.15) -> Manifest:
    """Assign connected recording/artist/hash groups deterministically to one split.

    Non-training-authorized items are omitted if their group lands in train, not
    silently reassigned, preserving group isolation and a stable split policy.
    """
    if not (0 <= train_fraction <= 1 and 0 <= validation_fraction <= 1
            and train_fraction + validation_fraction <= 1):
        raise ValueError("invalid split fractions")
    records = sorted((item for item in items if _eligible(item)), key=lambda item: item.track_id)
    _validate_items(records)
    parents = list(range(len(records)))

    def root(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    owners: dict[tuple[str, str], int] = {}
    for i, item in enumerate(records):
        for field in ("recording_id", "artist_id", "sha256"):
            key = (field, getattr(item, field))
            if key in owners:
                parents[root(i)] = root(owners[key])
            else:
                owners[key] = i
    groups: dict[int, list[ManifestItem]] = {}
    for i, item in enumerate(records):
        groups.setdefault(root(i), []).append(item)
    result = []
    for group in groups.values():
        # A canonical set of identities makes the assignment independent of input order.
        identity = json.dumps(sorted((x.track_id, x.recording_id, x.artist_id, x.sha256)
                                     for x in group), separators=(",", ":"))
        digest = hashlib.sha256((str(seed) + "\0" + identity).encode()).digest()
        value = int.from_bytes(digest[:8], "big") / 2**64
        split = ("train" if value < train_fraction else
                 "validation" if value < train_fraction + validation_fraction else "test")
        for item in group:
            if split != "train" or item.permissions.model_training:
                result.append(ManifestItem(item.track_id, item.recording_id, item.artist_id,
                                           item.sha256, item.permissions, item.rights_verified, split))
    result.sort(key=lambda item: item.track_id)
    _validate_leakage(result)
    return Manifest("sonaris-manifest-v1", str(seed), tuple(result))


@dataclass(frozen=True)
class Judgment:
    query_id: str
    candidate_id: str
    aspect: str
    relevance: float


def evaluate_rankings(rankings: Mapping[str, Mapping[str, Sequence[str]]],
                      judgments: Iterable[Judgment]) -> dict[str, dict]:
    """Evaluate explicit judgments only; unjudged returned items count as misses.

    Rankings are aspect -> query ID -> ordered candidate IDs. Recall and nDCG
    denominators use all supplied judgments for the query, not just returned IDs.
    """
    truth: dict[str, dict[str, dict[str, float]]] = {}
    for j in judgments:
        if j.aspect not in ASPECTS or not j.query_id or not j.candidate_id:
            raise ValueError("invalid judgment")
        if not math.isfinite(j.relevance) or j.relevance < 0:
            raise ValueError("relevance must be finite and nonnegative")
        candidates = truth.setdefault(j.aspect, {}).setdefault(j.query_id, {})
        if j.candidate_id in candidates:
            raise ValueError("duplicate judgment")
        candidates[j.candidate_id] = j.relevance
    report = {}
    for aspect in ASPECTS:
        queries = truth.get(aspect, {})
        precision = recall = reciprocal = ndcg = 0.0
        covered = 0
        failures = []
        for query, relevant in sorted(queries.items()):
            ordered = list(rankings.get(aspect, {}).get(query, ()))[:TOP_RESULTS]
            if len(set(ordered)) != len(ordered):
                raise ValueError("rankings must not contain duplicate candidates")
            covered += bool(ordered)
            positives = sum(value > 0 for value in relevant.values())
            found = sum(relevant.get(candidate, 0) > 0 for candidate in ordered)
            precision += found / TOP_RESULTS
            recall += found / positives if positives else 0
            reciprocal += next((1 / rank for rank, candidate in enumerate(ordered, 1)
                                if relevant.get(candidate, 0) > 0), 0)
            dcg = sum((2 ** relevant.get(candidate, 0) - 1) / math.log2(rank + 1)
                      for rank, candidate in enumerate(ordered, 1))
            ideal = sum((2 ** value - 1) / math.log2(rank + 1)
                        for rank, value in enumerate(sorted(relevant.values(), reverse=True)[:TOP_RESULTS], 1))
            ndcg += dcg / ideal if ideal else 0
            if not found:
                failures.append(query)
        count = len(queries)
        report[aspect] = {"queries": count, "judgments": sum(map(len, queries.values())),
                          "coverage": covered / count if count else None,
                          "precision_at_5": precision / count if count else None,
                          "recall_at_5": recall / count if count else None,
                          "mrr_at_5": reciprocal / count if count else None,
                          "ndcg_at_5": ndcg / count if count else None,
                          "failures": failures}
    return report


def compare_baselines(baselines: Mapping[str, Mapping[str, Mapping[str, Sequence[str]]]],
                      judgments: Iterable[Judgment]) -> dict[str, dict]:
    """Evaluate supplied baseline outputs against the identical judgment set."""
    frozen = tuple(judgments)
    return {name: evaluate_rankings(rankings, frozen) for name, rankings in sorted(baselines.items())}


def latency_report(measurements: Mapping[str, Sequence[float]]) -> dict[str, dict]:
    """Summarize caller-measured seconds; no measurements are invented."""
    report = {}
    for name, samples in sorted(measurements.items()):
        values = sorted(float(value) for value in samples)
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("latencies must be finite nonnegative seconds")
        def percentile(p: float) -> float | None:
            if not values:
                return None
            position = (len(values) - 1) * p
            lower = math.floor(position)
            upper = math.ceil(position)
            return values[lower] + (values[upper] - values[lower]) * (position - lower)
        report[name] = {"count": len(values), "p50_s": percentile(.5), "p95_s": percentile(.95)}
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """Evaluate local, explicitly supplied baseline rankings and judgments."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="frozen manifest JSON")
    parser.add_argument("--judgments", required=True, help="JSON array of judgment objects")
    parser.add_argument("--rankings", required=True, help="JSON baseline -> aspect -> query -> ranked IDs")
    parser.add_argument("--latencies", help="optional JSON stage -> measured seconds array")
    parser.add_argument("--split", choices=("validation", "test"), default="test")
    parser.add_argument("--output", required=True, help="new report JSON path")
    args = parser.parse_args(argv)

    def read_json(path: str):
        with Path(path).open(encoding="utf-8") as stream:
            return json.load(stream)

    manifest = Manifest.load(args.manifest)
    eligible = {item.track_id for item in manifest.items if item.split == args.split}
    judgments = [Judgment(**entry) for entry in read_json(args.judgments)]
    if any(j.query_id not in eligible or j.candidate_id not in eligible for j in judgments):
        raise ValueError("judgments must reference tracks in the selected manifest split")
    rankings = read_json(args.rankings)
    for baseline in rankings.values():
        for aspect, queries in baseline.items():
            if aspect not in ASPECTS:
                raise ValueError("invalid ranking aspect")
            for query, candidates in queries.items():
                if query not in eligible or any(candidate not in eligible for candidate in candidates):
                    raise ValueError("rankings must reference tracks in the selected manifest split")
    report = {
        "manifest_version": manifest.version,
        "manifest_seed": manifest.seed,
        "split": args.split,
        "eligible_tracks": len(eligible),
        "baselines": compare_baselines(rankings, judgments),
        "latencies": latency_report(read_json(args.latencies)) if args.latencies else {},
    }
    with Path(args.output).open("x", encoding="utf-8") as stream:
        json.dump(report, stream, sort_keys=True, indent=2)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
