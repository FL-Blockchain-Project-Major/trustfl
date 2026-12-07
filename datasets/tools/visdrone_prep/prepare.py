#!/usr/bin/env python3
"""
Generic Dataset Preparation & Partitioning Tool for VisDrone / YOLO.

Validates raw images and annotations, converts to normalized YOLO labels,
and creates non-overlapping partitions for federated edge clients.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from PIL import Image
from trustfl_ml.dataset import VISDRONE_CLASSES, VisDroneParser

_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
_VISDRONE_SEQUENCE_STEM = re.compile(r"(?P<sequence>\d{7})_\d+_[a-z]_\d+")


def _usable_images(images_dir: Path, annotations_dir: Path) -> list[Path]:
    """Return only readable images with at least one usable VisDrone label."""
    usable: list[Path] = []
    for image in sorted(path for path in images_dir.iterdir() if path.suffix.lower() in _IMAGE_SUFFIXES):
        annotation = annotations_dir / f"{image.stem}.txt"
        if not annotation.is_file():
            continue
        try:
            with Image.open(image) as opened:
                width, height = opened.size
            if width <= 0 or height <= 0:
                continue
            if any(
                VisDroneParser.parse_annotation_line(line, width, height) is not None
                for line in annotation.read_text(encoding="utf-8").splitlines()
            ):
                usable.append(image)
        except (OSError, UnicodeDecodeError):
            continue
    return usable


def _dirichlet_counts(
    rng: random.Random, total_samples: int, num_clients: int, alpha: float
) -> list[int]:
    """Allocate every client one sample, then distribute the remainder by weight.

    Largest-remainder allocation preserves the requested total exactly and avoids
    the rounding correction that previously removed the sole sample from client 0.
    """
    counts = [1] * num_clients
    remaining = total_samples - num_clients
    if remaining == 0:
        return counts

    weights = [rng.gammavariate(alpha, 1.0) for _ in range(num_clients)]
    total_weight = sum(weights)
    quotas = [weight / total_weight * remaining for weight in weights]
    whole = [int(quota) for quota in quotas]
    counts = [base + extra for base, extra in zip(counts, whole, strict=True)]
    leftovers = remaining - sum(whole)
    # Stable tie-breaking makes allocations reproducible for the same seed.
    for index in sorted(range(num_clients), key=lambda i: (-(quotas[i] - whole[i]), i))[:leftovers]:
        counts[index] += 1
    return counts


def _copy_pairs(
    images: list[Path],
    ann_dir: Path,
    dest_img_dir: Path,
    dest_ann_dir: Path,
) -> int:
    """Copy or hard-link verified image/annotation pairs into destination directories."""
    dest_img_dir.mkdir(parents=True, exist_ok=True)
    dest_ann_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for img in images:
        ann = ann_dir / f"{img.stem}.txt"
        if not ann.is_file():
            continue
        dest_img = dest_img_dir / img.name
        dest_ann = dest_ann_dir / ann.name
        if not dest_img.exists():
            try:
                os.link(str(img), str(dest_img))
            except OSError:
                shutil.copy2(str(img), str(dest_img))
        if not dest_ann.exists():
            shutil.copy2(str(ann), str(dest_ann))
        copied += 1
    return copied


def _sequence_id(image: Path) -> str:
    match = _VISDRONE_SEQUENCE_STEM.fullmatch(image.stem)
    if match is None:
        raise ValueError(
            f"Cannot determine VisDrone source sequence from filename: {image.name}"
        )
    return match.group("sequence")


def _sequence_features(
    images: list[Path], annotations_dir: Path
) -> tuple[dict[str, list[Path]], dict[str, Counter[int]], dict[str, Counter[int]]]:
    grouped_images: dict[str, list[Path]] = defaultdict(list)
    grouped_boxes: dict[str, Counter[int]] = defaultdict(Counter)
    grouped_presence: dict[str, Counter[int]] = defaultdict(Counter)
    for image in images:
        sequence = _sequence_id(image)
        annotation = annotations_dir / f"{image.stem}.txt"
        with Image.open(image) as opened:
            width, height = opened.size
        present: set[int] = set()
        for line in annotation.read_text(encoding="utf-8").splitlines():
            label = VisDroneParser.parse_annotation_line(line, width, height)
            if label is not None:
                class_id = label[0]
                grouped_boxes[sequence][class_id] += 1
                present.add(class_id)
        grouped_images[sequence].append(image)
        grouped_presence[sequence].update(present)
    return dict(grouped_images), dict(grouped_boxes), dict(grouped_presence)


def _assign_sequence_groups(
    grouped_images: dict[str, list[Path]],
    grouped_boxes: dict[str, Counter[int]],
    grouped_presence: dict[str, Counter[int]],
    ratios: dict[str, float],
    seed: int,
) -> dict[str, list[str]]:
    if len(grouped_images) < len(ratios):
        raise ValueError("Not enough independent VisDrone sequences for all requested partitions")
    if not ratios or any(ratio <= 0 for ratio in ratios.values()):
        raise ValueError("Every sequence partition must have a positive target ratio")
    if abs(sum(ratios.values()) - 1.0) > 1e-6:
        raise ValueError("Sequence partition target ratios must sum to 1")

    image_total = sum(len(images) for images in grouped_images.values())
    presence_totals: Counter[int] = Counter()
    box_totals: Counter[int] = Counter()
    for sequence in grouped_images:
        presence_totals.update(grouped_presence[sequence])
        box_totals.update(grouped_boxes[sequence])

    rng = random.Random(seed)
    group_ties = {sequence: rng.random() for sequence in grouped_images}
    ordered_groups = sorted(
        grouped_images,
        key=lambda sequence: (
            -(
                sum(
                    grouped_presence[sequence][class_id] / presence_totals[class_id]
                    for class_id in range(len(VISDRONE_CLASSES))
                    if presence_totals[class_id]
                )
                + 0.2 * len(grouped_images[sequence]) / image_total
            ),
            group_ties[sequence],
            sequence,
        ),
    )

    assigned: dict[str, list[str]] = {name: [] for name in ratios}
    image_counts: Counter[str] = Counter()
    presence_counts: dict[str, Counter[int]] = {name: Counter() for name in ratios}
    box_counts: dict[str, Counter[int]] = {name: Counter() for name in ratios}

    def assignment_cost(partition: str, sequence: str) -> float:
        current_images = image_counts[partition]
        next_images = current_images + len(grouped_images[sequence])
        cost = (next_images / image_total - ratios[partition]) ** 2
        cost -= (current_images / image_total - ratios[partition]) ** 2
        for class_id in range(len(VISDRONE_CLASSES)):
            total_presence = presence_totals[class_id]
            if total_presence:
                current = presence_counts[partition][class_id]
                following = current + grouped_presence[sequence][class_id]
                target = ratios[partition]
                cost += 0.05 * (
                    (following / total_presence - target) ** 2
                    - (current / total_presence - target) ** 2
                )
            total_boxes = box_totals[class_id]
            if total_boxes:
                current = box_counts[partition][class_id]
                following = current + grouped_boxes[sequence][class_id]
                target = ratios[partition]
                cost += 0.05 * (
                    (following / total_boxes - target) ** 2
                    - (current / total_boxes - target) ** 2
                )
        return cost

    partition_ties = {name: rng.random() for name in ratios}
    for sequence in ordered_groups:
        partition = min(
            ratios,
            key=lambda name: (assignment_cost(name, sequence), partition_ties[name], name),
        )
        assigned[partition].append(sequence)
        image_counts[partition] += len(grouped_images[sequence])
        presence_counts[partition].update(grouped_presence[sequence])
        box_counts[partition].update(grouped_boxes[sequence])

    if any(not sequences for sequences in assigned.values()):
        raise ValueError("Sequence-aware partitioning produced an empty partition")
    return assigned


def _class_distribution(
    sequences: list[str],
    grouped_images: dict[str, list[Path]],
    grouped_boxes: dict[str, Counter[int]],
    grouped_presence: dict[str, Counter[int]],
) -> dict[str, Any]:
    boxes: Counter[int] = Counter()
    images_with_class: Counter[int] = Counter()
    for sequence in sequences:
        boxes.update(grouped_boxes[sequence])
        images_with_class.update(grouped_presence[sequence])
    return {
        "images": sum(len(grouped_images[sequence]) for sequence in sequences),
        "boxes": sum(boxes.values()),
        "per_class": {
            VISDRONE_CLASSES[class_id + 1]: {
                "images": images_with_class[class_id],
                "boxes": boxes[class_id],
            }
            for class_id in range(len(VISDRONE_CLASSES))
        },
    }


def _directory_sha256(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(path for path in directory.rglob("*") if path.is_file()):
        digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()


def partition_dataset(
    images_dir: Path | str,
    annotations_dir: Path | str,
    output_dir: Path | str,
    num_clients: int = 3,
    samples_per_client: int | None = 50,
    seed: int = 42,
    dirichlet: bool = False,
    alpha: float = 0.5,
    held_out_val_samples: int = 0,
    held_out_test_samples: int = 0,
) -> dict[str, Any]:
    """
    Creates client partitions from source VisDrone dataset.
    Generates:
      output_dir/client_{i}/train/{images,annotations}
      output_dir/client_{i}/val/{images,annotations}
    When test samples are requested, assigns complete VisDrone source sequences to
    train, validation, and test before distributing train sequences among clients.
    """
    img_dir = Path(images_dir)
    ann_dir = Path(annotations_dir)
    out_dir = Path(output_dir)

    if num_clients < 1:
        raise ValueError(f"num_clients must be at least 1, got {num_clients}")
    if held_out_val_samples < 0:
        raise ValueError(
            f"held_out_val_samples must be non-negative, got {held_out_val_samples}"
        )
    if held_out_test_samples < 0:
        raise ValueError(
            f"held_out_test_samples must be non-negative, got {held_out_test_samples}"
        )
    if samples_per_client is not None and samples_per_client < 1:
        raise ValueError(f"samples_per_client must be positive or None, got {samples_per_client}")
    if dirichlet and alpha <= 0:
        raise ValueError(f"alpha must be greater than 0 for Dirichlet partitioning, got {alpha}")

    print(f"==> Validating source dataset at {img_dir} and {ann_dir}...")
    stats = VisDroneParser.validate_dataset(img_dir, ann_dir, check_images_readable=True)
    print(
        f"Source verified: {stats['valid_pairs']} valid image-annotation pairs ({stats['total_boxes']} bounding boxes)."
    )

    rng = random.Random(seed)
    valid_images = _usable_images(img_dir, ann_dir)
    held_out_val_imgs: list[Path] = []
    held_out_test_imgs: list[Path] = []
    grouped_images: dict[str, list[Path]] = {}
    grouped_boxes: dict[str, Counter[int]] = {}
    grouped_presence: dict[str, Counter[int]] = {}
    train_sequences: list[str] = []
    val_sequences: list[str] = []
    test_sequences: list[str] = []

    if held_out_test_samples > 0:
        if samples_per_client is not None:
            raise ValueError(
                "samples_per_client must be None when assigning complete sequences to clients"
            )
        if held_out_val_samples == 0:
            raise ValueError("Three-way partitioning requires held-out validation samples")
        if len(valid_images) <= held_out_val_samples + held_out_test_samples:
            raise ValueError("Three-way partitioning must leave training samples")

        grouped_images, grouped_boxes, grouped_presence = _sequence_features(valid_images, ann_dir)
        train_count = len(valid_images) - held_out_val_samples - held_out_test_samples
        split_assignment = _assign_sequence_groups(
            grouped_images,
            grouped_boxes,
            grouped_presence,
            {
                "train": train_count / len(valid_images),
                "global_val": held_out_val_samples / len(valid_images),
                "global_test": held_out_test_samples / len(valid_images),
            },
            seed,
        )
        train_sequences = split_assignment["train"]
        val_sequences = split_assignment["global_val"]
        test_sequences = split_assignment["global_test"]
        held_out_val_imgs = sorted(
            (image for sequence in val_sequences for image in grouped_images[sequence]),
            key=lambda image: image.name,
        )
        held_out_test_imgs = sorted(
            (image for sequence in test_sequences for image in grouped_images[sequence]),
            key=lambda image: image.name,
        )

        train_group_images = {sequence: grouped_images[sequence] for sequence in train_sequences}
        train_group_boxes = {sequence: grouped_boxes[sequence] for sequence in train_sequences}
        train_group_presence = {
            sequence: grouped_presence[sequence] for sequence in train_sequences
        }
        client_names = [f"client_{i}" for i in range(num_clients)]
        if dirichlet:
            client_targets = _dirichlet_counts(rng, train_count, num_clients, alpha)
            client_ratios = {
                client: count / sum(client_targets)
                for client, count in zip(client_names, client_targets, strict=True)
            }
        else:
            client_ratios = dict.fromkeys(client_names, 1 / num_clients)
        client_assignment = _assign_sequence_groups(
            train_group_images,
            train_group_boxes,
            train_group_presence,
            client_ratios,
            seed + 1,
        )
        client_images_map = {
            i: sorted(
                (
                    image
                    for sequence in client_assignment[f"client_{i}"]
                    for image in grouped_images[sequence]
                ),
                key=lambda image: image.name,
            )
            for i in range(num_clients)
        }
    else:
        if samples_per_client is None:
            raise ValueError("samples_per_client is required without a held-out test partition")
        min_needed = num_clients + held_out_val_samples
        if len(valid_images) < min_needed:
            raise ValueError(
                "Cannot create non-empty isolated client partitions: "
                f"{len(valid_images)} usable samples for {num_clients} clients "
                f"with {held_out_val_samples} held-out val samples."
            )
        rng.shuffle(valid_images)
        train_pool = valid_images
        if held_out_val_samples > 0:
            held_out_val_imgs = valid_images[:held_out_val_samples]
            train_pool = valid_images[held_out_val_samples:]

        if dirichlet:
            total_target_samples = min(len(train_pool), num_clients * samples_per_client)
            client_counts = _dirichlet_counts(rng, total_target_samples, num_clients, alpha)
            offset = 0
            client_images_map = {}
            for i, count in enumerate(client_counts):
                client_images_map[i] = train_pool[offset : offset + count]
                offset += count
        else:
            client_images_map = {}
            for i in range(num_clients):
                start_idx = i * samples_per_client
                end_idx = min(start_idx + samples_per_client, len(train_pool))
                client_images_map[i] = train_pool[start_idx:end_idx]

    manifest: dict[str, Any] = {
        "seed": seed,
        "num_clients": num_clients,
        "requested_samples_per_client": samples_per_client,
        "requested_held_out_val_samples": held_out_val_samples,
        "requested_held_out_test_samples": held_out_test_samples,
        "held_out_val_samples": len(held_out_val_imgs),
        "held_out_test_samples": len(held_out_test_imgs),
        "source_provenance": {
            "images_sha256": _directory_sha256(img_dir),
            "annotations_sha256": _directory_sha256(ann_dir),
            "valid_pairs": stats["valid_pairs"],
            "total_boxes": stats["total_boxes"],
            "usable_images": len(valid_images),
        },
        "clients": {},
    }

    if held_out_val_imgs:
        gval_img_dir = out_dir / "global_val" / "images"
        gval_ann_dir = out_dir / "global_val" / "annotations"
        _copy_pairs(held_out_val_imgs, ann_dir, gval_img_dir, gval_ann_dir)
        manifest["global_val"] = {
            "samples": len(held_out_val_imgs),
            "images_dir": str(gval_img_dir),
            "annotations_dir": str(gval_ann_dir),
        }
        if held_out_test_imgs:
            manifest["global_val"]["class_distribution"] = _class_distribution(
                val_sequences, grouped_images, grouped_boxes, grouped_presence
            )
    if held_out_test_imgs:
        test_img_dir = out_dir / "global_test" / "images"
        test_ann_dir = out_dir / "global_test" / "annotations"
        _copy_pairs(held_out_test_imgs, ann_dir, test_img_dir, test_ann_dir)
        manifest["global_test"] = {
            "samples": len(held_out_test_imgs),
            "images_dir": str(test_img_dir),
            "annotations_dir": str(test_ann_dir),
            "class_distribution": _class_distribution(
                test_sequences, grouped_images, grouped_boxes, grouped_presence
            ),
        }

    if held_out_val_imgs:
        all_client_train = [
            image
            for i in range(num_clients)
            for image in client_images_map.get(i, [])
        ]
        ctrain_img_dir = out_dir / "centralized_train" / "images"
        ctrain_ann_dir = out_dir / "centralized_train" / "annotations"
        _copy_pairs(all_client_train, ann_dir, ctrain_img_dir, ctrain_ann_dir)
        manifest["centralized_train"] = {
            "samples": len(all_client_train),
            "images_dir": str(ctrain_img_dir),
            "annotations_dir": str(ctrain_ann_dir),
        }

    if held_out_test_imgs:
        manifest["sequence_group_split"] = {
            "strategy": "deterministic_multilabel_sequence_greedy_v1",
            "sequence_key": "seven_digit_prefix_before_first_underscore",
            "sequence_groups": {
                "train": len(train_sequences),
                "global_val": len(val_sequences),
                "global_test": len(test_sequences),
            },
            "sequence_ids": {
                "train": sorted(train_sequences),
                "global_val": sorted(val_sequences),
                "global_test": sorted(test_sequences),
            },
            "splits": {
                "train": _class_distribution(
                    train_sequences, grouped_images, grouped_boxes, grouped_presence
                ),
                "global_val": manifest["global_val"]["class_distribution"],
                "global_test": manifest["global_test"]["class_distribution"],
            },
        }
        manifest["centralized_train"]["class_distribution"] = manifest[
            "sequence_group_split"
        ]["splits"]["train"]

    for i in range(num_clients):
        cid = f"client_{i}"
        client_train_dir = out_dir / cid / "train"
        client_val_dir = out_dir / cid / "val"

        client_images = client_images_map.get(i, [])

        if held_out_val_imgs:
            train_imgs = client_images
            val_imgs = held_out_val_imgs
        elif len(client_images) > 1:
            train_cutoff = max(1, int(len(client_images) * 0.8))
            train_imgs = client_images[:train_cutoff]
            val_imgs = client_images[train_cutoff:]
        else:
            train_imgs = client_images
            val_imgs = client_images

        _copy_pairs(
            train_imgs,
            ann_dir,
            client_train_dir / "images",
            client_train_dir / "annotations",
        )
        _copy_pairs(
            val_imgs,
            ann_dir,
            client_val_dir / "images",
            client_val_dir / "annotations",
        )

        manifest["clients"][cid] = {
            "train_samples": len(train_imgs),
            "val_samples": len(val_imgs),
            "train_images_dir": str(client_train_dir / "images"),
            "train_annotations_dir": str(client_train_dir / "annotations"),
            "val_images_dir": str(client_val_dir / "images"),
            "val_annotations_dir": str(client_val_dir / "annotations"),
        }
        if held_out_test_imgs:
            client_sequences = client_assignment[cid]
            manifest["clients"][cid]["sequence_groups"] = len(client_sequences)
            manifest["clients"][cid]["sequence_groups_ids"] = sorted(client_sequences)
            manifest["clients"][cid]["class_distribution"] = _class_distribution(
                client_sequences, grouped_images, grouped_boxes, grouped_presence
            )

    manifest_file = out_dir / "dataset_manifest.json"
    manifest_file.write_text(json.dumps(manifest, indent=2))
    print(f"Dataset partitions prepared for {num_clients} clients in {out_dir}")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="TrustFL VisDrone Dataset Preparation Tool")
    parser.add_argument(
        "--images", default="datasets/raw/visdrone/images", help="Path to raw images"
    )
    parser.add_argument(
        "--annotations", default="datasets/raw/visdrone/annotations", help="Path to raw annotations"
    )
    parser.add_argument(
        "--output",
        default="datasets/processed/partitions",
        help="Output path for client partitions",
    )
    parser.add_argument("--clients", type=int, default=3, help="Number of clients")
    parser.add_argument(
        "--samples-per-client",
        type=int,
        default=None,
        help="Training samples per client; defaults to all samples with --held-out-test, otherwise 30",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed for shuffling")
    parser.add_argument(
        "--dirichlet", action="store_true", help="Use Dirichlet distribution for non-IID partition"
    )
    parser.add_argument(
        "--alpha", type=float, default=0.5, help="Dirichlet concentration parameter alpha"
    )
    parser.add_argument(
        "--held-out-val",
        type=int,
        default=0,
        help="Optional number of disjoint held-out validation samples to reserve",
    )
    parser.add_argument(
        "--held-out-test",
        type=int,
        default=0,
        help="Optional number of sequence-disjoint final test samples to reserve",
    )
    args = parser.parse_args()

    if args.samples_per_client is not None and args.samples_per_client < 0:
        parser.error("--samples-per-client cannot be negative")
    if args.samples_per_client == 0:
        samples_per_client = None
    elif args.samples_per_client is not None:
        samples_per_client = args.samples_per_client
    else:
        samples_per_client = None if args.held_out_test > 0 else 30

    partition_dataset(
        images_dir=args.images,
        annotations_dir=args.annotations,
        output_dir=args.output,
        num_clients=args.clients,
        samples_per_client=samples_per_client,
        seed=args.seed,
        dirichlet=args.dirichlet,
        alpha=args.alpha,
        held_out_val_samples=args.held_out_val,
        held_out_test_samples=args.held_out_test,
    )
