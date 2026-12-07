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


def _make_sequence_dataset(
    root: Path, sequence_count: int = 15, images_per_sequence: int = 4
) -> tuple[Path, Path]:
    images = root / "images"
    annotations = root / "annotations"
    images.mkdir(parents=True)
    annotations.mkdir()
    image_index = 0
    for sequence in range(sequence_count):
        for frame in range(images_per_sequence):
            image = images / f"{sequence:07d}_{frame:05d}_d_{image_index:07d}.jpg"
            Image.new("RGB", (64, 64), color=(image_index % 255, 100, 150)).save(image)
            category = 1 + (sequence + frame) % 10
            (annotations / f"{image.stem}.txt").write_text(
                f"10,10,20,20,1,{category},0,0\n",
                encoding="utf-8",
            )
            image_index += 1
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


def test_three_way_partition_keeps_sequences_and_clients_disjoint_and_reproducible(
    tmp_path: Path,
) -> None:
    images, annotations = _make_sequence_dataset(tmp_path / "source")
    first = partition_dataset(
        images,
        annotations,
        tmp_path / "first",
        num_clients=3,
        samples_per_client=None,
        seed=42,
        held_out_val_samples=8,
        held_out_test_samples=8,
    )
    second = partition_dataset(
        images,
        annotations,
        tmp_path / "second",
        num_clients=3,
        samples_per_client=None,
        seed=42,
        held_out_val_samples=8,
        held_out_test_samples=8,
    )

    split_ids = first["sequence_group_split"]["sequence_ids"]
    assert split_ids == second["sequence_group_split"]["sequence_ids"]
    assert not set(split_ids["train"]) & set(split_ids["global_val"])
    assert not set(split_ids["train"]) & set(split_ids["global_test"])
    assert not set(split_ids["global_val"]) & set(split_ids["global_test"])
    assert set().union(*(set(ids) for ids in split_ids.values())) == {
        f"{sequence:07d}" for sequence in range(15)
    }

    client_sequences = [
        set(meta["sequence_groups_ids"]) for meta in first["clients"].values()
    ]
    assert all(
        not left & right
        for index, left in enumerate(client_sequences)
        for right in client_sequences[index + 1 :]
    )
    assert set().union(*client_sequences) == set(split_ids["train"])

    def names(directory: str) -> set[str]:
        return {path.name for path in Path(directory).iterdir() if path.is_file()}

    train_names = set().union(
        *(names(meta["train_images_dir"]) for meta in first["clients"].values())
    )
    val_names = names(first["global_val"]["images_dir"])
    test_names = names(first["global_test"]["images_dir"])
    centralized_names = names(first["centralized_train"]["images_dir"])
    assert not train_names & val_names
    assert not train_names & test_names
    assert not val_names & test_names
    assert centralized_names == train_names
    assert len(train_names | val_names | test_names) == 60

    for split in ("train", "global_val", "global_test"):
        distribution = first["sequence_group_split"]["splits"][split]
        assert distribution["images"] > 0
        assert distribution["boxes"] > 0
        assert len(distribution["per_class"]) == 10
