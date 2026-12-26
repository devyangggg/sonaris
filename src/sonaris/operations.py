"""Inventory an existing catalogue and private object store without downloading audio.

Run with python -m sonaris.operations. Source categories are a JSON object mapping
rights source IDs to the curator-supplied labels open_licensed or contributed.
Latencies map stage names to arrays of observed durations in seconds.
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from .catalogue import CatalogRepository
from .config import Settings
from .domain import ANALYSIS_VERSION
from .evaluation import latency_report
from .storage import LocalObjectStore


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load(path):
    with Path(path).open(encoding="utf-8") as stream:
        return json.load(stream, object_pairs_hook=_unique_object)


def inventory(repository, source_categories: Mapping[str, str] | None = None,
              latencies: Mapping[str, Sequence[float]] | None = None) -> dict:
    """Summarize currently eligible tracks and actual stored object sizes."""
    if source_categories is not None and (not isinstance(source_categories, Mapping) or any(
        not isinstance(key, str) or not key.strip()
        or value not in ("open_licensed", "contributed") for key, value in source_categories.items()
    )):
        raise ValueError("source categories must map nonempty source IDs to open_licensed or contributed")
    if latencies is not None and (not isinstance(latencies, Mapping) or any(
        not isinstance(name, str) or not name.strip() or not isinstance(samples, list)
        or any(type(value) not in (int, float) for value in samples)
        for name, samples in latencies.items()
    )):
        raise ValueError("latencies must map stage names to arrays of numeric seconds")
    latency = latency_report(latencies or {})
    categories = source_categories or {}
    training = Counter({"permitted": 0, "not_permitted": 0})
    readiness = Counter({"analyzed": 0, "not_analyzed": 0})
    sources = Counter()
    rows = repository._execute(
        "SELECT r.data AS rights_data, EXISTS(SELECT 1 FROM analyses a "
        "WHERE a.track_id=t.track_id AND a.version=?) AS analyzed "
        "FROM tracks t JOIN rights r ON r.rights_id=t.rights_id", (ANALYSIS_VERSION,)
    )
    for row in rows:
        rights = json.loads(row["rights_data"])
        permissions = rights["permissions"]
        if not (rights["verified"] and permissions["catalogue_storage"]
                and permissions["catalogue_analysis"] and permissions["recommendation_visibility"]):
            continue
        training["permitted" if permissions.get("model_training", False) else "not_permitted"] += 1
        readiness["analyzed" if row["analyzed"] else "not_analyzed"] += 1
        sources[categories.get(rights["source_id"], "unknown")] += 1

    usage = {}
    for prefix in ("catalog/", "queries/"):
        count = size = 0
        cursor = None
        while True:
            objects, cursor = repository.object_store.list_object_sizes(prefix, limit=1000, cursor=cursor)
            count += len(objects)
            size += sum(object_size for _, object_size in objects)
            if cursor is None:
                break
        usage[prefix] = {"objects": count, "bytes": size}
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "provenance": {"database": "existing catalogue", "object_sizes": "object listing",
                       "source_categories": "curator_supplied" if source_categories is not None else "not_supplied",
                       "latencies": "caller_observed" if latencies is not None else "not_measured"},
        "catalogue": {"eligible_tracks": sum(training.values()), "training_permission": dict(training),
                      "analysis_readiness": dict(readiness), "rights_source": dict(sorted(sources.items()))},
        "object_usage": usage,
        "latencies": latency if latency else "not_measured",
        "limitations": [
            "Eligibility reflects current stored rights, not independent rights verification.",
            "Analyzed means an analysis exists for the current analysis version, not feature quality or coverage.",
            "Source categories are curator-supplied; unmapped sources are unknown.",
            "Object listings and catalogue counts are not an atomic snapshot; sizes exclude unlisted prefixes and storage overhead.",
            "Latency samples are caller observations, not independently measured or representative benchmarks.",
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", help="existing database URL (defaults to configured database)")
    parser.add_argument("--source-categories", help="JSON mapping rights source IDs to category labels")
    parser.add_argument("--latencies", help="JSON mapping stage names to observed seconds arrays")
    parser.add_argument("--output", required=True, help="new report JSON path")
    args = parser.parse_args(argv)
    categories = _load(args.source_categories) if args.source_categories else None
    latencies = _load(args.latencies) if args.latencies else None
    if args.source_categories and categories is None:
        raise ValueError("source categories must be a JSON object")
    if args.latencies and latencies is None:
        raise ValueError("latencies must be a JSON object")
    database_url = args.database_url or Settings.from_env().database_url
    store = None
    if database_url.startswith("sqlite:"):
        if not database_url.startswith("sqlite:///"):
            raise ValueError("SQLite URL must start with sqlite:///")
        path = database_url.removeprefix("sqlite:///")
        if path == ":memory:" or not Path(path).is_file():
            raise ValueError("an existing SQLite database file is required")
        root = Path(os.environ.get("SONARIS_LOCAL_OBJECT_ROOT", path + ".objects"))
        if not root.is_dir():
            raise ValueError("an existing local object root is required")
        store = LocalObjectStore(root)
    repository = CatalogRepository(database_url, object_store=store)
    try:
        report = inventory(repository, categories, latencies)
    finally:
        repository.db.close()
    with Path(args.output).open("x", encoding="utf-8") as stream:
        json.dump(report, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
