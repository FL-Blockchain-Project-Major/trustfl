#!/usr/bin/env python3
"""Split a dataset directory (images/ + annotations/ and/or labels/) into N non-overlapping client folders."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
from pathlib import Path


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_matching_sidecar(src_dir: Path, dst_dir: Path, stem: str) -> bool:
    for ext in (".txt", ".json"):
        candidate = src_dir / f"{stem}{ext}"
        if candidate.is_file():
            shutil.copy2(candidate, dst_dir / candidate.name)
            return True
    return False


def split_dataset(src_dir: Path, out_dir: Path, num_clients: int, seed: int) -> dict:
    if num_clients < 2:
        raise ValueError("num_clients must be >= 2")
    images_dir = src_dir / "images"
    annotations_dir = src_dir / "annotations"
    labels_dir = src_dir / "labels"
    if not images_dir.is_dir():
        raise FileNotFoundError(f"Expected images directory at {images_dir}")

    has_annotations = annotations_dir.is_dir()
    has_labels = labels_dir.is_dir()

    images = sorted(p for p in images_dir.iterdir() if p.is_file())
    if len(images) < num_clients:
        raise ValueError(f"Not enough images ({len(images)}) for {num_clients} clients")

    rng = random.Random(seed)
    shuffled = list(images)
    rng.shuffle(shuffled)

    seen: set[str] = set()
    manifest: dict = {"seed": seed, "num_clients": num_clients, "clients": {}}

    for idx in range(num_clients):
        cid = f"client-{idx + 1:03d}"
        c_img_dir = out_dir / cid / "images"
        c_img_dir.mkdir(parents=True, exist_ok=True)
        c_ann_dir = out_dir / cid / "annotations"
        c_lbl_dir = out_dir / cid / "labels"
        if has_annotations:
            c_ann_dir.mkdir(parents=True, exist_ok=True)
        if has_labels:
            c_lbl_dir.mkdir(parents=True, exist_ok=True)

        subset = shuffled[idx::num_clients]
        digest = hashlib.sha256()
        paired_annotations = 0
        paired_labels = 0
        for img in subset:
            if img.name in seen:
                raise RuntimeError(f"Duplicate image assignment detected: {img.name}")
            seen.add(img.name)
            shutil.copy2(img, c_img_dir / img.name)
            digest.update(img.name.encode("utf-8"))
            digest.update(_sha256_file(img).encode("ascii"))

            if has_annotations and _copy_matching_sidecar(annotations_dir, c_ann_dir, img.stem):
                paired_annotations += 1
            if has_labels and _copy_matching_sidecar(labels_dir, c_lbl_dir, img.stem):
                paired_labels += 1

        entry: dict = {
            "count": len(subset),
            "checksum": f"sha256:{digest.hexdigest()}",
        }
        if has_annotations:
            entry["paired_annotations"] = paired_annotations
        if has_labels:
            entry["paired_labels"] = paired_labels
        manifest["clients"][cid] = entry

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "split_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--src",
        type=Path,
        required=True,
        help="Source dataset directory with images/ and annotations/ (and/or labels/)",
    )
    parser.add_argument("--out", type=Path, required=True, help="Output directory for client splits")
    parser.add_argument("--num-clients", type=int, default=3)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    manifest = split_dataset(args.src, args.out, args.num_clients, args.seed)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
