#!/usr/bin/env python3
"""
Generic Dataset Preparation & Partitioning Tool for VisDrone / YOLO.

Validates raw images and annotations, converts to normalized YOLO labels,
and creates non-overlapping partitions for federated edge clients.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
from pathlib import Path
from typing import Any

from PIL import Image
from trustfl_ml.dataset import VisDroneParser

_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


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


def partition_dataset(
    images_dir: Path | str,
    annotations_dir: Path | str,
    output_dir: Path | str,
    num_clients: int = 3,
    samples_per_client: int = 50,
    seed: int = 42,
    dirichlet: bool = False,
    alpha: float = 0.5,
) -> dict[str, Any]:
    """
    Creates client partitions from source VisDrone dataset.
    Generates:
      output_dir/client_{i}/train/images
      output_dir/client_{i}/train/annotations
      output_dir/client_{i}/val/images
      output_dir/client_{i}/val/annotations
    """
    img_dir = Path(images_dir)
    ann_dir = Path(annotations_dir)
    out_dir = Path(output_dir)

    if num_clients < 1:
        raise ValueError(f"num_clients must be at least 1, got {num_clients}")
    if samples_per_client < 1:
        raise ValueError(f"samples_per_client must be at least 1, got {samples_per_client}")
    if dirichlet and alpha <= 0:
        raise ValueError(f"alpha must be greater than 0 for Dirichlet partitioning, got {alpha}")

    print(f"==> Validating source dataset at {img_dir} and {ann_dir}...")
    stats = VisDroneParser.validate_dataset(img_dir, ann_dir, check_images_readable=True)
    print(
        f"Source verified: {stats['valid_pairs']} valid image-annotation pairs ({stats['total_boxes']} bounding boxes)."
    )

    # Shuffle with seed instead of sequential slices for realistic data partitioning
    rng = random.Random(seed)
    valid_images = _usable_images(img_dir, ann_dir)
    if len(valid_images) < num_clients:
        raise ValueError(
            "Cannot create non-empty isolated client partitions: "
            f"{len(valid_images)} usable samples for {num_clients} clients."
        )
    rng.shuffle(valid_images)

    if dirichlet:
        # Realistic non-IID split: proportions drawn from Dirichlet distribution
        total_target_samples = min(len(valid_images), num_clients * samples_per_client)
        client_counts = _dirichlet_counts(rng, total_target_samples, num_clients, alpha)

        offset = 0
        client_images_map: dict[int, list[Path]] = {}
        for i, count in enumerate(client_counts):
            client_images_map[i] = valid_images[offset : offset + count]
            offset += count
    else:
        client_images_map = {}
        for i in range(num_clients):
            start_idx = i * samples_per_client
            end_idx = min(start_idx + samples_per_client, len(valid_images))
            client_images_map[i] = valid_images[start_idx:end_idx]

    manifest: dict[str, Any] = {"clients": {}}

    for i in range(num_clients):
        cid = f"client_{i}"
        client_train_dir = out_dir / cid / "train"
        client_val_dir = out_dir / cid / "val"

        (client_train_dir / "images").mkdir(parents=True, exist_ok=True)
        (client_train_dir / "annotations").mkdir(parents=True, exist_ok=True)
        (client_val_dir / "images").mkdir(parents=True, exist_ok=True)
        (client_val_dir / "annotations").mkdir(parents=True, exist_ok=True)

        client_images = client_images_map.get(i, [])

        if len(client_images) > 1:
            train_cutoff = max(1, int(len(client_images) * 0.8))
            train_imgs = client_images[:train_cutoff]
            val_imgs = client_images[train_cutoff:]
        else:
            train_imgs = client_images
            val_imgs = client_images

        # Populate train
        for img in train_imgs:
            ann = ann_dir / f"{img.stem}.txt"
            if ann.is_file():
                dest_img = client_train_dir / "images" / img.name
                dest_ann = client_train_dir / "annotations" / ann.name
                if not dest_img.exists():
                    try:
                        os.link(str(img), str(dest_img))
                    except OSError:
                        shutil.copy2(str(img), str(dest_img))
                if not dest_ann.exists():
                    shutil.copy2(str(ann), str(dest_ann))

        # Populate val
        for img in val_imgs:
            ann = ann_dir / f"{img.stem}.txt"
            if ann.is_file():
                dest_img = client_val_dir / "images" / img.name
                dest_ann = client_val_dir / "annotations" / ann.name
                if not dest_img.exists():
                    try:
                        os.link(str(img), str(dest_img))
                    except OSError:
                        shutil.copy2(str(img), str(dest_img))
                if not dest_ann.exists():
                    shutil.copy2(str(ann), str(dest_ann))

        manifest["clients"][cid] = {
            "train_samples": len(train_imgs),
            "val_samples": len(val_imgs),
            "train_images_dir": str(client_train_dir / "images"),
            "train_annotations_dir": str(client_train_dir / "annotations"),
            "val_images_dir": str(client_val_dir / "images"),
            "val_annotations_dir": str(client_val_dir / "annotations"),
        }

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
    parser.add_argument("--samples-per-client", type=int, default=30, help="Samples per client")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for shuffling")
    parser.add_argument(
        "--dirichlet", action="store_true", help="Use Dirichlet distribution for non-IID partition"
    )
    parser.add_argument(
        "--alpha", type=float, default=0.5, help="Dirichlet concentration parameter alpha"
    )
    args = parser.parse_args()

    partition_dataset(
        images_dir=args.images,
        annotations_dir=args.annotations,
        output_dir=args.output,
        num_clients=args.clients,
        samples_per_client=args.samples_per_client,
        seed=args.seed,
        dirichlet=args.dirichlet,
        alpha=args.alpha,
    )
