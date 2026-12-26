"""Run an offline benchmark on a frozen manifest and explicit judgments.

Optional B1 JSON contains ``model``, ``version``, ``license`` and ``vectors``;
``vectors`` maps selected track IDs to objects with ``sha256`` and ``vector``.
Vectors are external frozen encoder outputs, not an encoder or trained model.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter
from typing import Sequence

from sonaris.calibration import Calibrator
from sonaris.catalogue import CatalogRepository
from sonaris.domain import ANALYSIS_VERSION, ASPECTS, Analysis, AspectFeature, Candidate, SearchOptions
from sonaris.evaluation import Judgment, Manifest, evaluate_rankings, latency_report
from sonaris.retrieval import rank


def _usable(feature: AspectFeature | None) -> bool:
    return bool(feature and feature.state == "ready" and feature.vector and any(feature.vector))


def _read(path: str) -> tuple[object, str]:
    data = Path(path).read_bytes()
    return json.loads(data), hashlib.sha256(data).hexdigest()


def _mix_candidates(data: object, candidates: dict[str, Candidate]) -> tuple[dict, dict[str, Candidate]]:
    if not isinstance(data, dict) or set(data) != {"model", "version", "license", "vectors"}:
        raise ValueError("mix vectors require model, version, license and vectors")
    if any(not isinstance(data[key], str) or not data[key].strip() for key in ("model", "version", "license")):
        raise ValueError("mix model metadata must be nonempty strings")
    vectors = data["vectors"]
    if not isinstance(vectors, dict) or not vectors or set(vectors) != candidates.keys():
        raise ValueError("mix vectors must cover every selected split track")
    result = {}
    dimension = None
    for track_id, entry in sorted(vectors.items()):
        if not isinstance(entry, dict) or set(entry) != {"sha256", "vector"} or entry["sha256"] != candidates[track_id].sha256:
            raise ValueError("mix vector identity/hash mismatch")
        vector = entry["vector"]
        if (not isinstance(vector, list) or not vector or
                any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in vector) or
                not any(vector)):
            raise ValueError("mix vectors must be nonzero finite numeric arrays")
        if dimension is not None and len(vector) != dimension:
            raise ValueError("incompatible mix vector dimensions")
        dimension = len(vector)
        candidate = candidates[track_id]
        feature = AspectFeature("overall", "ready", tuple(vector), {}, data["version"])
        analysis = Analysis(candidate.sha256, candidate.analysis.duration_s, data["version"], {"overall": feature})
        result[track_id] = replace(candidate, analysis=analysis)
    return {key: data[key] for key in ("model", "version", "license")}, result


def run_benchmark(manifest: Manifest, judgments: Sequence[Judgment], repository: CatalogRepository,
                  *, split: str = "test", mix_vectors: object | None = None,
                  calibrator: Calibrator | None = None) -> dict:
    """Rank the selected split using only currently eligible catalogue analyses."""
    if split not in {"test", "validation"}:
        raise ValueError("split must be test or validation")
    # Apply the same validation as loading a frozen manifest, including split leakage.
    from sonaris.evaluation import _eligible, _validate_items, _validate_leakage
    if manifest.version != "sonaris-manifest-v1":
        raise ValueError("unsupported manifest version")
    _validate_items(manifest.items)
    _validate_leakage(manifest.items)
    if any(item.split not in {"train", "validation", "test"} or not _eligible(item)
           or (item.split == "train" and not item.permissions.model_training) for item in manifest.items):
        raise ValueError("invalid or ineligible manifest item")
    selected = {item.track_id: item for item in manifest.items if item.split == split}
    if not selected or not judgments:
        raise ValueError("benchmark requires eligible tracks and explicit judgments in the selected split")
    if calibrator is not None and split != "test":
        raise ValueError("calibrated benchmark requires the held-out test split")
    candidates = {}
    for track_id, item in sorted(selected.items()):
        candidate = repository.get_candidate(track_id)
        if candidate is None:
            raise ValueError(f"missing or currently ineligible catalogue track: {track_id}")
        if candidate.sha256 != item.sha256 or candidate.analysis.sha256 != item.sha256:
            raise ValueError(f"catalogue identity/hash mismatch: {track_id}")
        if candidate.rights != item.permissions:
            raise ValueError(f"catalogue permissions changed since manifest: {track_id}")
        if candidate.analysis.version != ANALYSIS_VERSION:
            raise ValueError(f"incompatible DSP analysis version: {track_id}")
        candidates[track_id] = candidate
    for aspect in ASPECTS:
        signatures = {(f.version, len(f.vector)) for c in candidates.values()
                      if (f := c.analysis.features.get(aspect)) is not None and _usable(f)}
        if len(signatures) > 1:
            raise ValueError(f"incompatible {aspect} vectors")
    for j in judgments:
        if (not isinstance(j, Judgment)
                or any(not isinstance(value, str) or not value for value in
                       (j.query_id, j.candidate_id, j.aspect))
                or isinstance(j.relevance, bool) or not isinstance(j.relevance, (int, float))
                or not math.isfinite(j.relevance) or j.relevance < 0):
            raise ValueError("invalid judgment")
    # The helper validates aspects and duplicate judgments.
    evaluate_rankings({}, judgments)
    for j in judgments:
        if j.query_id not in selected or j.candidate_id not in selected:
            raise ValueError("judgments must reference tracks in the selected split")
        query, target = selected[j.query_id], selected[j.candidate_id]
        if query.track_id == target.track_id or query.sha256 == target.sha256 or query.recording_id == target.recording_id:
            raise ValueError("judgment leaks the query recording")
    models = {"B0": (candidates, "overall", None), "B2": (candidates, None, None)}
    mix_metadata = None
    if mix_vectors is not None:
        mix_metadata, mix = _mix_candidates(mix_vectors, candidates)
        models["B1"] = (mix, "overall", None)
    active_calibration = []
    if calibrator is not None:
        for candidate in candidates.values():
            calibrator.assert_compatible(
                manifest, analysis_version=candidate.analysis.version,
                feature_versions={name: feature.version
                                  for name, feature in candidate.analysis.features.items()
                                  if _usable(feature)},
            )
        active_calibration = [name for name in ASPECTS if calibrator.aspects[name]["active"]]
        if active_calibration:
            models["B2_calibrated"] = (candidates, None, calibrator)
    queries = {aspect: sorted({j.query_id for j in judgments if j.aspect == aspect}) for aspect in ASPECTS}
    reports = {}
    for name, (pool, fixed_aspect, applied_calibrator) in sorted(models.items()):
        rankings = {aspect: {} for aspect in ASPECTS}
        samples = []
        counts = {}
        for aspect in ASPECTS:
            selected_aspects = ASPECTS if name.startswith("B2") and aspect == "overall" else (fixed_aspect or aspect,)
            def available(track_id: str) -> bool:
                c = pool.get(track_id)
                return bool(c and any((a != "lyrics" or c.rights.lyrics_analysis)
                                      and _usable(c.analysis.features.get(a))
                                      for a in selected_aspects))
            counts[aspect] = {"eligible": len(selected),
                              "available": sum(available(track_id) for track_id in selected),
                              "missing": sum(not available(track_id) for track_id in selected),
                              "queries": len(queries[aspect]),
                              "judgments": sum(j.aspect == aspect for j in judgments)}
            for query_id in queries[aspect]:
                if not available(query_id):
                    rankings[aspect][query_id] = []
                    continue
                query = pool[query_id]
                eligible_pool = [c for tid, c in pool.items()
                                 if selected[tid].recording_id != selected[query_id].recording_id]
                reference = query.analysis
                if "lyrics" in selected_aspects and not query.rights.lyrics_analysis:
                    reference = replace(reference, features={key: feature for key, feature in reference.features.items()
                                                             if key != "lyrics"})
                options = SearchOptions(aspects=selected_aspects)
                start = perf_counter()
                hits = rank(reference, eligible_pool, options,
                            exclude_track_id=query_id, calibrator=applied_calibrator)
                samples.append(perf_counter() - start)
                rankings[aspect][query_id] = [hit.track_id for hit in hits]
        reports[name] = {"status": "available", "rankings": rankings,
                         "coverage": counts, "metrics": evaluate_rankings(rankings, judgments),
                         "latencies": latency_report({"retrieval": samples})}
    if mix_metadata is None:
        reports["B1"] = {"status": "unavailable", "reason": "no frozen mix vectors supplied"}
    if calibrator is not None and not active_calibration:
        reports["B2_calibrated"] = {"status": "unavailable",
                                    "reason": "no aspect passed training and validation checks"}
    return {"report_version": "sonaris-benchmark-v1", "manifest_version": manifest.version,
            "manifest_seed": manifest.seed, "split": split, "eligible_tracks": len(selected),
            "analysis_version": ANALYSIS_VERSION, "mix_model": mix_metadata,
            "calibration": ({"version": calibrator.version, "active_aspects": active_calibration}
                            if calibrator is not None else None),
            "identity_limitations": "Recording and artist identities are curator-supplied; the catalogue does not store them, so manifest grouping cannot be independently verified against catalogue metadata.",
            "baselines": reports}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--judgments", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--split", choices=("test", "validation"), default="test")
    parser.add_argument("--mix-vectors")
    parser.add_argument("--calibration", help="validated calibration artifact; test split only")
    parser.add_argument("--measured-latencies", help="JSON queue and upload_analysis samples in seconds")
    args = parser.parse_args(argv)
    if args.database_url.startswith("sqlite:"):
        if not args.database_url.startswith("sqlite:///") or args.database_url == "sqlite:///:memory:":
            raise ValueError("benchmark requires an existing SQLite database file")
        database_path = Path(args.database_url.removeprefix("sqlite:///"))
        if not database_path.is_file():
            raise ValueError("database must be an existing local file")
    elif not args.database_url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise ValueError("database URL must use SQLite or PostgreSQL")
    manifest = Manifest.load(args.manifest)
    _, manifest_hash = _read(args.manifest)
    judgment_data, judgment_hash = _read(args.judgments)
    if (not isinstance(judgment_data, list)
            or any(not isinstance(entry, dict)
                   or set(entry) != {"query_id", "candidate_id", "aspect", "relevance"}
                   for entry in judgment_data)):
        raise ValueError("judgments must be an array of judgment objects")
    judgments = [Judgment(**entry) for entry in judgment_data]
    mix, mix_hash = _read(args.mix_vectors) if args.mix_vectors else (None, None)
    calibration = Calibrator.load(args.calibration) if args.calibration else None
    calibration_hash = (hashlib.sha256(Path(args.calibration).read_bytes()).hexdigest()
                        if args.calibration else None)
    timing_data, timing_hash = (_read(args.measured_latencies)
                                if args.measured_latencies else (None, None))
    if timing_data is not None and (not isinstance(timing_data, dict)
                                    or set(timing_data) != {"queue", "upload_analysis"}
                                    or any(not isinstance(values, list) or not values
                                           for values in timing_data.values())
                                    or any(type(value) not in (int, float)
                                           for values in timing_data.values() for value in values)):
        raise ValueError("measured latencies need nonempty queue and upload_analysis arrays")
    repository = CatalogRepository(args.database_url)
    try:
        report = run_benchmark(manifest, judgments, repository, split=args.split,
                               mix_vectors=mix, calibrator=calibration)
    finally:
        repository.db.close()
    report["upload_job_latencies"] = (latency_report(timing_data) if timing_data is not None
                                      else {"status": "not_measured"})
    report["inputs"] = {"manifest_sha256": manifest_hash, "judgments_sha256": judgment_hash,
                        "mix_vectors_sha256": mix_hash, "calibration_sha256": calibration_hash,
                        "measured_latencies_sha256": timing_hash}
    with Path(args.output).open("x", encoding="utf-8") as stream:
        json.dump(report, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
