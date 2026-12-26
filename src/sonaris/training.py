"""Small, explicitly supervised rhythm/drum projection; no pretrained weights."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np

from .evaluation import Manifest, _eligible, _validate_items, _validate_leakage


@dataclass(frozen=True)
class Triplet:
    anchor: str
    positive: str
    negative: str
    aspect: str


def _loss_and_gradient(matrix: np.ndarray, anchor: np.ndarray, positive: np.ndarray,
                       negative: np.ndarray, margin: float) -> tuple[float, np.ndarray]:
    ap = anchor - positive
    an = anchor - negative
    projected_positive = matrix @ ap
    projected_negative = matrix @ an
    loss = margin + projected_positive @ projected_positive - projected_negative @ projected_negative
    if loss <= 0:
        return 0.0, np.zeros_like(matrix)
    gradient = 2 * (np.outer(projected_positive, ap) - np.outer(projected_negative, an))
    return float(loss), gradient


def train_adapter(manifest: Manifest, vectors: Mapping[str, Mapping[str, Sequence[float]]],
                  triplets: Sequence[Triplet], *, aspect: str, checkpoint: str | Path | None = None,
                  epochs: int = 50, learning_rate: float = 0.01, margin: float = 0.2,
                  seed: int = 0) -> dict:
    """Train from same-split, verified training-permitted catalogue triplets only.

    Vectors map track ID -> aspect -> numeric vector. Validation labels must be
    explicit too; a trained checkpoint is never selected without an improvement
    in held-out validation triplet accuracy over the identity projection.
    Test split labels and vectors never participate in training or selection.
    """
    if aspect not in {"rhythm", "drums"}:
        raise ValueError("adapter supports rhythm or drums")
    if epochs < 1 or not np.isfinite(learning_rate) or learning_rate <= 0 or not np.isfinite(margin) or margin <= 0:
        raise ValueError("epochs, learning rate and margin must be positive")
    _validate_items(manifest.items)
    _validate_leakage(manifest.items)
    if manifest.version != "sonaris-manifest-v1":
        raise ValueError("unsupported manifest version")
    items = {item.track_id: item for item in manifest.items}
    selected: dict[str, list[tuple[np.ndarray, np.ndarray, np.ndarray]]] = {"train": [], "validation": []}
    rejected = 0
    dimension = None
    for triplet in triplets:
        if triplet.aspect != aspect:
            continue
        ids = (triplet.anchor, triplet.positive, triplet.negative)
        examples = [items.get(track_id) for track_id in ids]
        if (len(set(ids)) != 3 or any(item is None for item in examples)
                or any(not _eligible(item) or not item.permissions.model_training for item in examples)
                or len({item.split for item in examples}) != 1
                or examples[0].split not in selected):
            rejected += 1
            continue
        try:
            arrays = tuple(np.asarray(vectors[track_id][aspect], dtype=np.float64) for track_id in ids)
        except KeyError:
            rejected += 1
            continue
        if any(array.ndim != 1 or array.size == 0 or not np.isfinite(array).all() for array in arrays):
            raise ValueError("vectors must be nonempty finite one-dimensional arrays")
        if dimension is None:
            dimension = arrays[0].size
        if any(array.size != dimension for array in arrays):
            raise ValueError("incompatible vector dimensions")
        selected[examples[0].split].append(arrays)
    train = selected["train"]
    validation = selected["validation"]
    if not train:
        return {"status": "not_trained", "reason": "no authorized labeled training triplets",
                "train_triplets": 0, "validation_triplets": len(validation),
                "rejected_triplets": rejected, "active": False}
    matrix = np.eye(dimension, dtype=np.float64)
    baseline = matrix.copy()
    rng = np.random.default_rng(seed)
    for _ in range(epochs):
        for index in rng.permutation(len(train)):
            _, gradient = _loss_and_gradient(matrix, *train[index], margin)
            matrix -= learning_rate * gradient
            if not np.isfinite(matrix).all():
                raise ValueError("training diverged; reduce learning rate or scale vectors")

    def metrics(weights: np.ndarray, examples: list) -> dict | None:
        if not examples:
            return None
        losses = [_loss_and_gradient(weights, *example, margin)[0] for example in examples]
        correct = [np.sum((weights @ (a - p)) ** 2) < np.sum((weights @ (a - n)) ** 2)
                   for a, p, n in examples]
        return {"triplets": len(examples), "accuracy": float(np.mean(correct)),
                "mean_margin_loss": float(np.mean(losses))}

    before = metrics(baseline, validation)
    after = metrics(matrix, validation)
    active = bool(before is not None and after is not None and after["accuracy"] > before["accuracy"])
    if checkpoint is not None:
        # Exclusive creation prevents accidental replacement of a versioned run.
        metadata = {"version": "sonaris-adapter-v1", "aspect": aspect, "seed": seed,
                    "epochs": epochs, "learning_rate": learning_rate, "margin": margin,
                    "manifest_version": manifest.version, "manifest_seed": manifest.seed,
                    "active": active}
        with Path(checkpoint).open("xb") as stream:
            np.savez_compressed(stream, matrix=matrix, metadata=json.dumps(metadata, sort_keys=True))
    return {"status": "trained", "train_triplets": len(train), "validation_triplets": len(validation),
            "rejected_triplets": rejected, "baseline_validation": before,
            "adapter_validation": after, "active": active,
            "checkpoint": str(checkpoint) if checkpoint is not None else None}


def load_adapter(path: str | Path) -> tuple[np.ndarray, dict]:
    """Read a local checkpoint without loading executable pickle data."""
    with np.load(path, allow_pickle=False) as data:
        matrix = np.asarray(data["matrix"], dtype=np.float64)
        metadata = json.loads(str(data["metadata"]))
    if (metadata.get("version") != "sonaris-adapter-v1" or metadata.get("aspect") not in {"rhythm", "drums"}
            or matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]
            or not matrix.size or not np.isfinite(matrix).all()):
        raise ValueError("invalid adapter checkpoint")
    return matrix, metadata


def main(argv: Sequence[str] | None = None) -> int:
    """Train from local manifest, vector and explicit triplet JSON files."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="frozen manifest JSON")
    parser.add_argument("--vectors", required=True, help="JSON track ID -> aspect -> vector")
    parser.add_argument("--triplets", required=True, help="JSON array of explicit triplet objects")
    parser.add_argument("--aspect", choices=("rhythm", "drums"), required=True)
    parser.add_argument("--checkpoint", required=True, help="new checkpoint path, created only if trained")
    parser.add_argument("--output", required=True, help="new training report JSON path")
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--learning-rate", type=float, default=0.01)
    parser.add_argument("--margin", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)

    def read_json(path: str):
        with Path(path).open(encoding="utf-8") as stream:
            return json.load(stream)

    manifest = Manifest.load(args.manifest)
    vectors = read_json(args.vectors)
    triplets = [Triplet(**item) for item in read_json(args.triplets)]
    # Reserve the report before producing a checkpoint so an existing report
    # cannot leave behind an otherwise unreported training artifact.
    with Path(args.output).open("x", encoding="utf-8") as stream:
        report = train_adapter(manifest, vectors, triplets, aspect=args.aspect,
                               checkpoint=args.checkpoint, epochs=args.epochs,
                               learning_rate=args.learning_rate, margin=args.margin, seed=args.seed)
        json.dump(report, stream, sort_keys=True, indent=2)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
