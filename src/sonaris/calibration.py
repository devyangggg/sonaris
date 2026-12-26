"""Opt-in, validation-gated calibration from explicit, rights-cleared judgments.

Run with ``python -m sonaris.calibration MANIFEST JUDGMENTS OUTPUT``.  The
judgments file is a JSON array of Judgment objects.  Calibration is not a
claim about recommendation quality or a probability of user preference.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
from typing import Iterable

from .catalogue import CatalogRepository
from .config import Settings
from .domain import ANALYSIS_VERSION, ASPECTS, SearchOptions
from .evaluation import Judgment, Manifest
from .retrieval import rank

CALIBRATOR_VERSION = "sonaris-calibrator-v1"
MIN_PER_CLASS = 2


def _number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1


def _manifest_hash(manifest: Manifest) -> str:
    data = json.dumps(asdict(manifest), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _predict(points: list[list[float]], value: float) -> float:
    if value <= points[0][0]:
        return points[0][1]
    for left, right in zip(points, points[1:]):
        if value <= right[0]:
            fraction = (value - left[0]) / (right[0] - left[0])
            return left[1] + fraction * (right[1] - left[1])
    return points[-1][1]


def _isotonic(rows: list[tuple[float, float]]) -> list[list[float]]:
    # Pool adjacent violators, grouping equal inputs before enforcing monotonicity.
    groups: list[list[float]] = []  # low x, high x, sum y, count
    for x, y in sorted(rows):
        if groups and groups[-1][1] == x:
            groups[-1][2] += y
            groups[-1][3] += 1
        else:
            groups.append([x, x, y, 1])
        while len(groups) > 1 and groups[-2][2] / groups[-2][3] > groups[-1][2] / groups[-1][3]:
            right = groups.pop()
            groups[-1][1] = right[1]
            groups[-1][2] += right[2]
            groups[-1][3] += right[3]
    points = []
    for low, high, total, count in groups:
        points.append([low, total / count])
        if high != low:
            points.append([high, total / count])
    return points


def _counts(rows: list[tuple[float, float]]) -> dict[str, int]:
    positive = sum(y > 0.5 for _, y in rows)
    return {"positive": positive, "negative": len(rows) - positive}


def _adequate(counts: dict[str, int]) -> bool:
    return min(counts.values()) >= MIN_PER_CLASS


@dataclass(frozen=True)
class Calibrator:
    manifest_version: str
    manifest_sha256: str
    analysis_version: str
    aspects: dict[str, dict]
    version: str = CALIBRATOR_VERSION

    def __post_init__(self) -> None:
        if (self.version != CALIBRATOR_VERSION or self.manifest_version != "sonaris-manifest-v1"
                or self.analysis_version != ANALYSIS_VERSION):
            raise ValueError("unsupported or stale calibrator version")
        if (not isinstance(self.manifest_sha256, str) or len(self.manifest_sha256) != 64
                or any(c not in "0123456789abcdef" for c in self.manifest_sha256)):
            raise ValueError("invalid manifest hash")
        if not isinstance(self.aspects, dict) or set(self.aspects) != set(ASPECTS):
            raise ValueError("invalid calibrator aspects")
        for entry in self.aspects.values():
            if not isinstance(entry, dict) or set(entry) != {"active", "inactive_reason", "feature_version", "train", "validation", "points"}:
                raise ValueError("invalid calibrator entry")
            if type(entry["active"]) is not bool:
                raise ValueError("invalid active flag")
            if entry["feature_version"] is not None and (not isinstance(entry["feature_version"], str) or not entry["feature_version"]):
                raise ValueError("invalid feature version")
            for split in ("train", "validation"):
                counts = entry[split]
                if (not isinstance(counts, dict) or set(counts) != {"positive", "negative"}
                        or any(type(n) is not int or n < 0 for n in counts.values())):
                    raise ValueError("invalid judgment counts")
            points = entry["points"]
            if not isinstance(points, list) or any(not isinstance(p, list) or len(p) != 2 or not all(_number(v) for v in p) for p in points):
                raise ValueError("invalid calibration points")
            if any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(points, points[1:])):
                raise ValueError("calibration points must be monotonic")
            if entry["active"]:
                if (entry["inactive_reason"] is not None or not points or not entry["feature_version"]
                        or not all(_adequate(entry[s]) for s in ("train", "validation"))):
                    raise ValueError("active calibration lacks evidence")
            else:
                expected_reason = ("insufficient_train" if not _adequate(entry["train"]) else
                                   "insufficient_validation" if not _adequate(entry["validation"]) else
                                   "no_improvement")
                if points or entry["inactive_reason"] != expected_reason:
                    raise ValueError("invalid inactive calibration")

    def score(self, aspect: str, raw_score: float) -> float:
        if aspect not in ASPECTS or not _number(raw_score):
            raise ValueError("invalid aspect or raw score")
        entry = self.aspects[aspect]
        return _predict(entry["points"], raw_score) if entry["active"] else float(raw_score)

    def assert_compatible(self, manifest: Manifest, *, analysis_version: str,
                          feature_versions: dict[str, str]) -> None:
        """Verify artifact provenance and all active feature versions before use.

        Call separately for each analysis being scored; feature_versions maps
        available aspect names to their feature versions. Absent or unavailable
        features should be omitted, as retrieval does not score them.
        """
        self.__post_init__()
        if not isinstance(manifest, Manifest) or manifest.version != self.manifest_version or _manifest_hash(manifest) != self.manifest_sha256:
            raise ValueError("calibrator manifest mismatch")
        if analysis_version != self.analysis_version:
            raise ValueError("calibrator analysis version mismatch")
        if not isinstance(feature_versions, dict):
            raise ValueError("feature versions must be a mapping")
        for aspect, entry in self.aspects.items():
            if (entry["active"] and aspect in feature_versions
                    and feature_versions[aspect] != entry["feature_version"]):
                raise ValueError(f"calibrator feature version mismatch: {aspect}")

    def save(self, path: str | Path) -> None:
        # Revalidate mutable nested data before persisting.
        self.__post_init__()
        with Path(path).open("x", encoding="utf-8") as stream:
            json.dump(asdict(self), stream, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")

    @classmethod
    def load(cls, path: str | Path) -> Calibrator:
        try:
            with Path(path).open(encoding="utf-8") as stream:
                data = json.load(stream)
            if not isinstance(data, dict) or set(data) != {"version", "manifest_version", "manifest_sha256", "analysis_version", "aspects"}:
                raise ValueError("invalid calibrator artifact")
            return cls(**data)
        except (TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError("invalid calibrator artifact") from exc


def fit(manifest_path: str | Path, repository: CatalogRepository,
        judgments: Iterable[Judgment]) -> Calibrator:
    """Fit on train and select against validation; reject any test observation.

    Both tracks must belong to the same split and retain current verified
    catalogue and training permissions. Manifest snapshots must also authorize
    training. Every observation must have compatible, current analyses.
    """
    manifest = Manifest.load(manifest_path)
    items = {item.track_id: item for item in manifest.items}
    rows = {a: {"train": [], "validation": []} for a in ASPECTS}
    versions: dict[str, str] = {}
    seen = set()
    for judgment in judgments:
        if not isinstance(judgment, Judgment):
            raise ValueError("invalid judgment")
        try:
            query_item, candidate_item = items[judgment.query_id], items[judgment.candidate_id]
        except KeyError as exc:
            raise ValueError("judgment track absent from manifest") from exc
        if "test" in (query_item.split, candidate_item.split):
            raise ValueError("test judgments cannot be used for calibration")
        if query_item.split != candidate_item.split:
            raise ValueError("judgment tracks must share a split")
        if judgment.aspect not in ASPECTS or not _number(judgment.relevance):
            raise ValueError("invalid judgment")
        key = (judgment.query_id, judgment.candidate_id, judgment.aspect)
        if key in seen:
            raise ValueError("duplicate judgment")
        seen.add(key)
        pair = []
        for item in (query_item, candidate_item):
            if not item.rights_verified or not item.permissions.model_training:
                raise PermissionError("manifest does not authorize training")
            candidate = repository.get_candidate(item.track_id)
            if candidate is None or not candidate.rights.model_training:
                raise PermissionError("current verified training rights required")
            if candidate.rights != item.permissions:
                raise PermissionError("current permissions differ from manifest")
            if candidate.sha256 != item.sha256 or candidate.analysis.sha256 != item.sha256:
                raise ValueError("track hash differs from manifest")
            if candidate.analysis.version != ANALYSIS_VERSION:
                raise ValueError("stale analysis version")
            feature = candidate.analysis.features.get(judgment.aspect)
            if feature is None or not feature.version:
                raise ValueError("missing aspect analysis")
            if judgment.aspect == "lyrics" and not candidate.rights.lyrics_analysis:
                raise PermissionError("lyrics analysis is not permitted")
            if judgment.aspect in versions and versions[judgment.aspect] != feature.version:
                raise ValueError("incompatible aspect analysis versions")
            versions[judgment.aspect] = feature.version
            pair.append(candidate)
        hits = rank(pair[0].analysis, [pair[1]], SearchOptions(aspects=(judgment.aspect,)))
        if not hits:
            raise ValueError("judgment analyses are not comparable")
        rows[judgment.aspect][query_item.split].append((hits[0].score, float(judgment.relevance)))
    aspects = {}
    for aspect in ASPECTS:
        train, validation = rows[aspect]["train"], rows[aspect]["validation"]
        train_counts, validation_counts = _counts(train), _counts(validation)
        points = []
        reason = ("insufficient_train" if not _adequate(train_counts) else
                  "insufficient_validation" if not _adequate(validation_counts) else
                  "no_improvement")
        if reason == "no_improvement":
            fitted = _isotonic(train)
            calibrated_loss = math.fsum((_predict(fitted, x) - y) ** 2 for x, y in validation)
            raw_loss = math.fsum((x - y) ** 2 for x, y in validation)
            if calibrated_loss < raw_loss:
                points = fitted
                reason = None
        aspects[aspect] = {"active": bool(points), "inactive_reason": reason,
                           "feature_version": versions.get(aspect), "train": train_counts,
                           "validation": validation_counts, "points": points}
    return Calibrator(manifest.version, _manifest_hash(manifest), ANALYSIS_VERSION, aspects)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("judgments", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.judgments.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("judgments must be a valid JSON array") from exc
    if not isinstance(data, list):
        raise ValueError("judgments must be a JSON array")
    try:
        judgments = [Judgment(**item) for item in data]
    except (TypeError, ValueError) as exc:
        raise ValueError("judgments must contain valid judgment objects") from exc
    repo = CatalogRepository(args.database_url or Settings.from_env().database_url)
    try:
        fit(args.manifest, repo, judgments).save(args.output)
    finally:
        repo.db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
