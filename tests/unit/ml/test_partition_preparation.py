"""Regression tests for deterministic, non-empty VisDrone client partitions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image
from trustfl_ml.dataset import DatasetValidationError

from datasets.tools.visdrone_prep.prepare import partition_dataset


def _make_dataset(root: Path, count: int) -> tuple[Path, Path]:
    images = root / "images"
    annotations = root / "annotations"
    images.mkdir(parents=True)
    annotations.mkdir()
    for index in range(count):
        Image.new("RGB", (64, 64), color=(index, 100, 150)).save(images / f"sample_{index:03d}.jpg")
        (annotations / f"sample_{index:03d}.txt").write_text(
            "10,10,20,20,1,1,0,0\n", encoding="utf-8"
        )
    return images, annotations


def test_dirichlet_partition_keeps_each_client_non_empty_and_isolated(tmp_path: Path) -> None:
    images, annotations = _make_dataset(tmp_path / "source", count=15)
    manifest = partition_dataset(
        images, annotations, tmp_path / "partitions", num_clients=3, samples_per_client=3,
        seed=42, dirichlet=True, alpha=0.5,
    )

    # This seed previously yielded [0, 1, 8] after rounding correction.
    train_image_sets: list[set[str]] = []
    for client in manifest["clients"].values():
        image_dir = Path(client["train_images_dir"])
        annotation_dir = Path(client["train_annotations_dir"])
        images_for_client = {path.name for path in image_dir.iterdir()}
        assert images_for_client
        assert images_for_client == {path.with_suffix(".jpg").name for path in annotation_dir.iterdir()}
        train_image_sets.append(images_for_client)

    assert not train_image_sets[0] & train_image_sets[1]
    assert not train_image_sets[0] & train_image_sets[2]
    assert not train_image_sets[1] & train_image_sets[2]
    on_disk_manifest = json.loads((tmp_path / "partitions" / "dataset_manifest.json").read_text())
    assert on_disk_manifest == manifest


def test_partition_rejects_insufficient_samples_for_non_empty_clients(tmp_path: Path) -> None:
    images, annotations = _make_dataset(tmp_path / "source", count=2)
    with pytest.raises(ValueError, match="non-empty isolated client partitions"):
        partition_dataset(images, annotations, tmp_path / "partitions", num_clients=3)


def test_partition_rejects_invalid_source_paths(tmp_path: Path) -> None:
    with pytest.raises(DatasetValidationError, match="Images directory not found"):
        partition_dataset(tmp_path / "missing-images", tmp_path / "missing-annotations", tmp_path / "out")
