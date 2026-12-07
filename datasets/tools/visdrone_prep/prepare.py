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


def partition_dataset(
    images_dir: Path | str,
    annotations_dir: Path | str,
    output_dir: Path | str,
    num_clients: int = 3,
    samples_per_client: int = 50,
    seed: int = 42,
    dirichlet: bool = False,
    alpha: float = 0.5,
    held_out_val_samples: int = 0,
) -> dict[str, Any]:
    """
    Creates client partitions from source VisDrone dataset.
    Generates:
      output_dir/client_{i}/train/{images,annotations}
      output_dir/client_{i}/val/{images,annotations}
    When `held_out_val_samples > 0`, reserves a strictly disjoint held-out validation
    set at `output_dir/global_val/{images,annotations}` and a union training set at
    `output_dir/centralized_train/{images,annotations}`.
    """
    img_dir = Path(images_dir)
    ann_dir = Path(annotations_dir)
    out_dir = Path(output_dir)

    if num_clients < 1:
        raise ValueError(f"num_clients must be at least 1, got {num_clients}")
    if samples_per_client < 1:
        raise ValueError(f"samples_per_client must be at least 1, got {samples_per_client}")
    if held_out_val_samples < 0:
        raise ValueError(
            f"held_out_val_samples must be non-negative, got {held_out_val_samples}"
        )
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
    min_needed = num_clients + held_out_val_samples
    if len(valid_images) < min_needed:
        raise ValueError(
            "Cannot create non-empty isolated client partitions: "
            f"{len(valid_images)} usable samples for {num_clients} clients "
            f"with {held_out_val_samples} held-out val samples."
        )
    rng.shuffle(valid_images)

    held_out_val_imgs: list[Path] = []
    train_pool = valid_images
    if held_out_val_samples > 0:
        held_out_val_imgs = valid_images[:held_out_val_samples]
        train_pool = valid_images[held_out_val_samples:]

    if dirichlet:
        # Realistic non-IID split: proportions drawn from Dirichlet distribution
        total_target_samples = min(len(train_pool), num_clients * samples_per_client)
        client_counts = _dirichlet_counts(rng, total_target_samples, num_clients, alpha)

        offset = 0
        client_images_map: dict[int, list[Path]] = {}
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
        "held_out_val_samples": len(held_out_val_imgs),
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

        all_client_train: list[Path] = []
        for i in range(num_clients):
            all_client_train.extend(client_images_map.get(i, []))
        ctrain_img_dir = out_dir / "centralized_train" / "images"
        ctrain_ann_dir = out_dir / "centralized_train" / "annotations"
        _copy_pairs(all_client_train, ann_dir, ctrain_img_dir, ctrain_ann_dir)
        manifest["centralized_train"] = {
            "samples": len(all_client_train),
            "images_dir": str(ctrain_img_dir),
            "annotations_dir": str(ctrain_ann_dir),
        }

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
    parser.add_argument(
        "--held-out-val",
        type=int,
        default=0,
        help="Optional number of disjoint held-out validation samples to reserve",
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
        held_out_val_samples=args.held_out_val,
    )
