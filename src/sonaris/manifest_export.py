"""Freeze an analyzed catalogue for offline evaluation without exporting audio."""
from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from .catalogue import CatalogRepository
from .config import Settings
from .domain import Permissions
from .evaluation import Manifest, ManifestItem, freeze_manifest


def freeze_catalogue(
    repository: CatalogRepository,
    identities: Mapping[str, Mapping[str, str]],
    *,
    seed: str = "0",
    train_fraction: float = 0.7,
    validation_fraction: float = 0.15,
) -> Manifest:
    """Use current approved tracks and curator-supplied recording/artist identities.

    Names are not reliable identity keys: a curator must explicitly assign stable
    IDs so related recordings and artists cannot land in different splits.
    """
    candidates = repository.list_candidates()
    if not candidates:
        raise ValueError("no approved, analyzed catalogue tracks are available")
    by_id = {candidate.track_id: candidate for candidate in candidates}
    if len(by_id) != len(candidates) or set(identities) != set(by_id):
        raise ValueError("identities must cover exactly the current approved, analyzed catalogue")

    items = []
    for track_id, candidate in sorted(by_id.items()):
        identity = identities[track_id]
        if not isinstance(identity, Mapping) or set(identity) != {"recording_id", "artist_id"}:
            raise ValueError(f"recording_id and artist_id are required for {track_id}")
        recording_id, artist_id = identity["recording_id"], identity["artist_id"]
        if not all(isinstance(value, str) and value.strip() for value in (recording_id, artist_id)):
            raise ValueError(f"recording_id and artist_id must be nonempty strings for {track_id}")
        rights: Permissions = candidate.rights
        if not (rights.catalogue_storage and rights.catalogue_analysis and rights.recommendation_visibility):
            raise ValueError(f"catalogue permissions were revoked for {track_id}")
        items.append(
            ManifestItem(track_id, recording_id, artist_id, candidate.sha256, rights, True)
        )
    return freeze_manifest(
        items, seed=seed, train_fraction=train_fraction,
        validation_fraction=validation_fraction,
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=None, help="same database used by the API and worker")
    parser.add_argument("--identities", required=True, help="JSON track ID -> recording_id and artist_id")
    parser.add_argument("--seed", default="0", help="fixed split seed")
    parser.add_argument("--train-fraction", type=float, default=0.7)
    parser.add_argument("--validation-fraction", type=float, default=0.15)
    parser.add_argument("--output", required=True, help="new manifest JSON path")
    args = parser.parse_args(argv)

    identities = json.loads(Path(args.identities).read_text(encoding="utf-8"),
                            object_pairs_hook=_unique_object)
    if not isinstance(identities, dict):
        raise ValueError("identities must be a JSON object keyed by track ID")
    repository = CatalogRepository(args.database_url or Settings.from_env().database_url)
    try:
        repository.init_schema()
        manifest = freeze_catalogue(repository, identities, seed=args.seed,
                                    train_fraction=args.train_fraction,
                                    validation_fraction=args.validation_fraction)
        manifest.save(args.output)
    finally:
        repository.db.close()
    counts = {split: sum(item.split == split for item in manifest.items)
              for split in ("train", "validation", "test")}
    print(json.dumps({"eligible_tracks": len(manifest.items), "splits": counts}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
