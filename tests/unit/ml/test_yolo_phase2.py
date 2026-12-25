"""
Phase 2 unit and integration regression tests for real YOLO dataset conversion,
pretrained weight provenance & class adaptation, FedAvg parameter propagation,
deterministic reproducibility, and evaluation integrity (100% offline-capable).
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import torch
from PIL import Image
from trustfl_core.flower_app import ClientApp, EvaluateIns, FitIns
from trustfl_ml.config import ClientNodeConfig, DatasetConfig, TrainingConfig
from trustfl_ml.dataset import VisDroneParser
from trustfl_ml.yolo_wrapper import (
    KNOWN_WEIGHT_SHA256,
    YOLODetector,
    _seed_everything,
    compute_file_sha256,
    verify_weights_checksum,
)
from ultralytics import YOLO

from apps.client.yolo_client import TrustFLYOLOClient
from apps.coordinator.coordinator import create_server_app
from datasets.tools.visdrone_prep.prepare import partition_dataset


def _write_synthetic_visdrone_dataset(
    root: Path,
    num_images: int = 6,
    size: tuple[int, int] = (96, 96),
) -> tuple[Path, Path]:
    img_dir = root / "images"
    ann_dir = root / "annotations"
    img_dir.mkdir(parents=True, exist_ok=True)
    ann_dir.mkdir(parents=True, exist_ok=True)

    for idx in range(num_images):
        stem = f"sample_{idx:03d}"
        img = Image.new("RGB", size, color=(30 + idx * 15, 80, 140))
        img.save(img_dir / f"{stem}.jpg")
        # Two valid VisDrone detections (categories 1=pedestrian, 4=car)
        ann_lines = [
            "10,12,24,28,1,1,0,0",
            "48,40,30,24,1,4,0,0",
        ]
        (ann_dir / f"{stem}.txt").write_text("\n".join(ann_lines) + "\n", encoding="utf-8")

    return img_dir, ann_dir


class TestYOLOPhase2Pipeline(unittest.TestCase):
    def test_edge_box_clipping_and_invalid_annotation_rejection(self) -> None:
        # Partially out-of-frame box (-10, -5, width=30, height=25) inside 100x100 -> [0..20] x [0..20]
        parsed = VisDroneParser.parse_annotation_line("-10,-5,30,25,1,4,0,0", 100, 100)
        self.assertIsNotNone(parsed)
        cls_id, xc, yc, bw, bh = parsed  # type: ignore[misc]
        self.assertEqual(cls_id, 3)  # VisDrone category 4 -> YOLO class 3
        self.assertAlmostEqual(xc, 0.10, places=6)
        self.assertAlmostEqual(yc, 0.10, places=6)
        self.assertAlmostEqual(bw, 0.20, places=6)
        self.assertAlmostEqual(bh, 0.20, places=6)
        self.assertGreaterEqual(xc - bw / 2.0, 0.0)
        self.assertLessEqual(xc + bw / 2.0, 1.0)

        # Entirely outside frame must be rejected cleanly
        self.assertIsNone(VisDroneParser.parse_annotation_line("120,120,20,20,1,4,0,0", 100, 100))
        # Ignored / non-target categories rejected
        self.assertIsNone(VisDroneParser.parse_annotation_line("10,10,20,20,0,0,0,0", 100, 100))
        self.assertIsNone(VisDroneParser.parse_annotation_line("10,10,20,20,1,11,0,0", 100, 100))

    def test_partition_disjoint_held_out_val_no_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_img, raw_ann = _write_synthetic_visdrone_dataset(root / "raw", num_images=8)
            out_dir = root / "partitions"
            manifest = partition_dataset(
                images_dir=raw_img,
                annotations_dir=raw_ann,
                output_dir=out_dir,
                num_clients=2,
                samples_per_client=3,
                seed=42,
                held_out_val_samples=2,
            )

            val_names = {
                p.name for p in Path(manifest["global_val"]["images_dir"]).iterdir() if p.is_file()
            }
            self.assertEqual(len(val_names), 2)

            c0_names = {p.name for p in Path(manifest["clients"]["client_0"]["train_images_dir"]).iterdir()}
            c1_names = {p.name for p in Path(manifest["clients"]["client_1"]["train_images_dir"]).iterdir()}
            cent_names = {
                p.name for p in Path(manifest["centralized_train"]["images_dir"]).iterdir()
            }

            self.assertEqual(len(c0_names), 3)
            self.assertEqual(len(c1_names), 3)
            self.assertFalse(c0_names & val_names)
            self.assertFalse(c1_names & val_names)
            self.assertFalse(c0_names & c1_names)
            self.assertEqual(cent_names, c0_names | c1_names)

    def test_weights_checksum_and_nc_adaptation_from_coco_checkpoint(self) -> None:
        self.assertIn("yolov8n.pt", KNOWN_WEIGHT_SHA256)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Create an offline COCO-shaped (nc=80) .pt checkpoint matching yolov8n.yaml
            coco_yolo = YOLO("yolov8n.yaml")
            ckpt_path = root / "offline_coco_yolov8n.pt"
            coco_yolo.save(str(ckpt_path))
            digest = compute_file_sha256(ckpt_path)

            # Valid checksum loads & adapts cleanly to nc=10
            detector = YOLODetector(
                model_name="yolov8n",
                num_classes=10,
                seed=42,
                device="cpu",
                weights_path=ckpt_path,
                weights_sha256=digest,
            )
            self.assertEqual(len(detector.model.model.names), 10)
            self.assertEqual(detector.model.model.names[0], "pedestrian")
            self.assertEqual(detector.model.model.names[3], "car")

            # Mismatched checksum fails safely
            with self.assertRaises(ValueError):
                verify_weights_checksum(ckpt_path, "0" * 64)

            # Missing weight file fails safely
            with self.assertRaises(FileNotFoundError):
                YOLODetector(
                    model_name="yolov8n",
                    num_classes=10,
                    weights_path=root / "nonexistent.pt",
                )

            # Corrupt weight file fails safely
            bad_pt = root / "corrupt.pt"
            bad_pt.write_bytes(b"not a pytorch checkpoint")
            with self.assertRaises((ValueError, TypeError, OSError, RuntimeError)):
                YOLODetector(
                    model_name="yolov8n",
                    num_classes=10,
                    weights_path=bad_pt,
                    weights_sha256=compute_file_sha256(bad_pt),
                )

    def test_coco_class_head_mapping_and_unmapped_classes(self) -> None:
        class_names = [
            "pedestrian",
            "people",
            "bicycle",
            "car",
            "van",
            "truck",
            "tricycle",
            "awning-tricycle",
            "bus",
            "motor",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = YOLO("yolov8n.yaml")
            source_detect = next(
                module
                for module in source.model.modules()
                if module.__class__.__name__ == "Detect"
            )
            source.model.names = {
                index: f"coco_class_{index}" for index in range(source_detect.nc)
            }
            source.model.names.update(
                {
                    0: "person",
                    1: "bicycle",
                    2: "car",
                    3: "motorcycle",
                    5: "bus",
                    7: "truck",
                }
            )
            for class_index, branch in enumerate(source_detect.cv3):
                with torch.no_grad():
                    branch[-1].weight.fill_(float(class_index + 1))
                    branch[-1].bias.copy_(
                        torch.arange(source_detect.nc, dtype=branch[-1].bias.dtype)
                    )

            checkpoint = root / "coco-shaped.pt"
            source.save(str(checkpoint))
            loaded_source = YOLO(str(checkpoint))

            adapted = YOLODetector(
                model_name="yolov8n",
                num_classes=10,
                seed=42,
                device="cpu",
                weights_path=checkpoint,
                weights_sha256=compute_file_sha256(checkpoint),
                class_names=class_names,
            )
            adapted_detect = next(
                module
                for module in adapted.model.model.modules()
                if module.__class__.__name__ == "Detect"
            )

            # VisDrone pedestrian/person and motor/motorcycle are explicit aliases;
            # the other transferred categories have exact COCO-name matches.
            mapped_classes = {0: 0, 2: 1, 3: 2, 5: 7, 8: 5, 9: 3}
            for level in range(adapted_detect.nl):
                for target_index, source_index in mapped_classes.items():
                    torch.testing.assert_close(
                        adapted_detect.cv3[level][-1].weight[target_index],
                        torch.full_like(
                            adapted_detect.cv3[level][-1].weight[target_index],
                            float(level + 1),
                        ),
                    )
                    self.assertEqual(
                        adapted_detect.cv3[level][-1].bias[target_index].item(),
                        float(source_index),
                    )
                for class_index in (1, 4, 6, 7):
                    self.assertFalse(
                        any(
                            torch.equal(
                                adapted_detect.cv3[level][-1].weight[class_index],
                                torch.full_like(
                                    adapted_detect.cv3[level][-1].weight[class_index],
                                    float(source_level + 1),
                                ),
                            )
                            for source_level in range(adapted_detect.nl)
                        )
                    )

            source_state = loaded_source.model.state_dict()
            adapted_state = adapted.model.model.state_dict()
            torch.testing.assert_close(
                adapted_state["model.0.conv.weight"], source_state["model.0.conv.weight"]
            )
            neck_key = next(key for key in source_state if key.startswith("model.21."))
            torch.testing.assert_close(adapted_state[neck_key], source_state[neck_key])
            class_hidden_key = "model.22.cv3.0.0.conv.weight"
            torch.testing.assert_close(
                adapted_state[class_hidden_key],
                source_state[class_hidden_key][: adapted_state[class_hidden_key].shape[0]],
            )
            self.assertEqual(
                adapted.weight_adaptation["class_mapping"],
                {
                    "pedestrian": "person",
                    "bicycle": "bicycle",
                    "car": "car",
                    "truck": "truck",
                    "bus": "bus",
                    "motor": "motorcycle",
                },
            )
            self.assertEqual(
                adapted.weight_adaptation["unmapped_target_classes"],
                ["people", "van", "tricycle", "awning-tricycle"],
            )
            self.assertEqual(adapted.weight_adaptation["mapped_class_count"], 6)
            self.assertGreater(
                adapted.weight_adaptation["class_head_output_tensors_transferred"], 0
            )

    def test_incompatible_pretrained_architecture_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = Path(tmp) / "yolov8s.pt"
            YOLO("yolov8s.yaml").save(str(checkpoint))
            with self.assertRaisesRegex(ValueError, "Incompatible YOLO architecture"):
                YOLODetector(
                    model_name="yolov8n",
                    num_classes=10,
                    seed=42,
                    device="cpu",
                    weights_path=checkpoint,
                    weights_sha256=compute_file_sha256(checkpoint),
                )

    def test_client_evaluate_uses_full_or_explicitly_limited_validation_partition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images_dir, annotations_dir = _write_synthetic_visdrone_dataset(
                root / "validation", num_images=21
            )
            for sample_limit, expected_count in ((None, 21), (5, 5)):
                config = ClientNodeConfig(
                    client_id="client_0",
                    federation_id="test_fed",
                    dataset_config=DatasetConfig(
                        images_dir=str(images_dir),
                        annotations_dir=str(annotations_dir),
                        val_images_dir=str(images_dir),
                        val_annotations_dir=str(annotations_dir),
                        max_samples=2,
                        val_max_samples=sample_limit,
                    ),
                    training_config=TrainingConfig(image_size=64, batch_size=2),
                )
                with patch("apps.client.yolo_client.YOLODetector") as detector_factory:
                    client = TrustFLYOLOClient(config)
                    detector = detector_factory.return_value

                    def evaluate_partition(**kwargs: object) -> dict[str, object]:
                        selected = YOLODetector._select_partition_images(
                            Path(str(kwargs["images_dir"])),
                            kwargs["max_samples"],  # type: ignore[arg-type]
                            0,
                            1,
                        )
                        return {
                            "loss": None,
                            "map50": 0.1,
                            "map50_95": 0.05,
                            "precision": 0.2,
                            "recall": 0.3,
                            "boxes_evaluated": len(selected) * 2,
                            "images_evaluated": len(selected),
                        }

                    detector.evaluate_on_dataset.side_effect = evaluate_partition
                    result = client.evaluate(EvaluateIns(parameters=[], config={}))

                    self.assertEqual(result.num_examples, expected_count)
                    self.assertEqual(result.metrics["images_evaluated"], expected_count)
                    self.assertEqual(
                        detector.evaluate_on_dataset.call_args.kwargs["max_samples"],
                        sample_limit,
                    )

    def test_client_fit_applies_separate_training_and_validation_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            images_dir, annotations_dir = _write_synthetic_visdrone_dataset(
                Path(tmp) / "dataset", num_images=8
            )
            config = ClientNodeConfig(
                client_id="client_0",
                federation_id="test_fed",
                dataset_config=DatasetConfig(
                    images_dir=str(images_dir),
                    annotations_dir=str(annotations_dir),
                    val_images_dir=str(images_dir),
                    val_annotations_dir=str(annotations_dir),
                    max_samples=3,
                    val_max_samples=5,
                ),
                training_config=TrainingConfig(image_size=64, batch_size=2),
            )
            with patch("apps.client.yolo_client.YOLODetector") as detector_factory:
                client = TrustFLYOLOClient(config)
                detector = detector_factory.return_value
                detector.train_on_dataset.return_value = {
                    "train_loss": 1.0,
                    "box_loss": 0.4,
                    "cls_loss": 0.3,
                    "dfl_loss": 0.3,
                    "samples_trained": 3,
                    "total_boxes": 6,
                }
                detector.evaluate_on_dataset.return_value = {
                    "val_loss": None,
                    "map50": 0.1,
                    "map50_95": 0.05,
                    "precision": 0.2,
                    "recall": 0.3,
                }
                detector.get_parameters.return_value = [[1.0]]

                client.fit(FitIns(parameters=[[0.0]], config={}))

                self.assertEqual(
                    detector.train_on_dataset.call_args.kwargs["max_samples"], 3
                )
                self.assertEqual(
                    detector.train_on_dataset.call_args.kwargs["val_max_samples"], 5
                )
                self.assertEqual(
                    detector.evaluate_on_dataset.call_args.kwargs["max_samples"], 5
                )

    def test_parameter_round_trip_preserves_state_names_shapes_and_dtypes(self) -> None:
        detector = YOLODetector(model_name="yolov8n", num_classes=10, seed=42, device="cpu")
        original_state = detector.model.model.state_dict()
        original_schema = {
            key: (tuple(tensor.shape), tensor.dtype)
            for key, tensor in original_state.items()
        }

        detector.set_parameters(detector.get_parameters())

        restored_state = detector.model.model.state_dict()
        self.assertEqual(tuple(restored_state), tuple(original_schema))
        for key, tensor in restored_state.items():
            self.assertEqual(tuple(tensor.shape), original_schema[key][0])
            self.assertEqual(tensor.dtype, original_schema[key][1])

    def test_missing_or_empty_dataset_and_bad_parameters_fail_clearly(self) -> None:
        detector = YOLODetector(model_name="yolov8n", num_classes=10, seed=42, device="cpu")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                detector.train_on_dataset(
                    images_dir=root / "missing_imgs",
                    annotations_dir=root / "missing_anns",
                    config=TrainingConfig(epochs=1, batch_size=2, image_size=64),
                )
            empty_imgs = root / "empty_imgs"
            empty_anns = root / "empty_anns"
            empty_imgs.mkdir()
            empty_anns.mkdir()
            with self.assertRaises(ValueError):
                detector.train_on_dataset(
                    images_dir=empty_imgs,
                    annotations_dir=empty_anns,
                    config=TrainingConfig(epochs=1, batch_size=2, image_size=64),
                )

        params = detector.get_parameters()
        with self.assertRaises(ValueError):
            detector.set_parameters(params[:-1])
        bad_params = [list(layer) for layer in params]
        bad_params[0][0] = float("nan")
        with self.assertRaises(ValueError):
            detector.set_parameters(bad_params)

    def test_federated_param_change_redistribution_eval_and_determinism(self) -> None:
        if os.getenv("TRUSTFL_YOLO_ISOLATED_SUBPROCESS") != "1":
            import subprocess
            import sys

            env = os.environ.copy()
            env["TRUSTFL_YOLO_ISOLATED_SUBPROCESS"] = "1"
            res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    __file__,
                    "-k",
                    "test_federated_param_change_redistribution_eval_and_determinism",
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, msg=f"{res.stdout}\n{res.stderr}")
            return

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_img, raw_ann = _write_synthetic_visdrone_dataset(root / "raw", num_images=8)
            part_dir = root / "parts"
            manifest = partition_dataset(
                images_dir=raw_img,
                annotations_dir=raw_ann,
                output_dir=part_dir,
                num_clients=2,
                samples_per_client=3,
                seed=7,
                held_out_val_samples=2,
            )

            def run_once() -> tuple[str, str, dict[str, object]]:
                # Earlier tests in the same process may change torch's thread count or RNG state;
                # pin both so the two runs below depend only on their own seeds.
                torch.set_default_dtype(torch.float32)
                torch.set_num_threads(1)
                torch.use_deterministic_algorithms(True, warn_only=True)
                _seed_everything(42)
                client_configs = {}
                for idx, cid in enumerate(("client_0", "client_1")):
                    cmeta = manifest["clients"][cid]
                    client_configs[cid] = ClientNodeConfig(
                        client_id=cid,
                        federation_id="test_fed",
                        dataset_config=DatasetConfig(
                            images_dir=cmeta["train_images_dir"],
                            annotations_dir=cmeta["train_annotations_dir"],
                            val_images_dir=manifest["global_val"]["images_dir"],
                            val_annotations_dir=manifest["global_val"]["annotations_dir"],
                            num_classes=10,
                        ),
                        training_config=TrainingConfig(
                            model_name="yolov8n",
                            epochs=1,
                            batch_size=2,
                            image_size=64,
                            learning_rate=0.005,
                            lrf=1.0,
                            warmup_epochs=0.0,
                            optimizer="SGD",
                            seed=42 + idx,
                            device="cpu",
                            workers=0,
                        ),
                    )

                global_model = YOLODetector(model_name="yolov8n", num_classes=10, seed=42, device="cpu")
                init_hash = global_model.parameter_hash()
                init_params = global_model.get_parameters()

                app = ClientApp(client_fn=lambda cid: TrustFLYOLOClient(client_configs[cid]))
                server = create_server_app(
                    num_rounds=1,
                    fraction_fit=1.0,
                    fraction_evaluate=1.0,
                    min_fit_clients=2,
                    random_seed=42,
                    initial_parameters=init_params,
                )
                round_res = server.fit_round(server_round=1, client_app=app, client_ids=["client_0", "client_1"])
                self.assertEqual(round_res["fit_metrics"]["num_successful_clients"], 2)

                global_model.set_parameters(server.parameters)
                final_hash = global_model.parameter_hash()
                self.assertNotEqual(init_hash, final_hash)

                eval_metrics = global_model.evaluate_on_dataset(
                    images_dir=manifest["global_val"]["images_dir"],
                    annotations_dir=manifest["global_val"]["annotations_dir"],
                    max_samples=None,
                    image_size=64,
                    batch_size=2,
                )
                return init_hash, final_hash, eval_metrics

            init_h1, final_h1, eval_1 = run_once()
            init_h2, final_h2, _eval_2 = run_once()

            self.assertEqual(init_h1, init_h2)
            self.assertEqual(final_h1, final_h2)
            self.assertFalse(eval_1["is_simulated"])
            self.assertEqual(eval_1["images_evaluated"], 2)
            self.assertEqual(eval_1["boxes_evaluated"], 4)
            self.assertIsNotNone(eval_1["map50"])
            self.assertIsNotNone(eval_1["map50_95"])
            self.assertEqual(eval_1["model_sha256"], final_h1)
            self.assertIsInstance(eval_1["per_class_map50"], dict)
            self.assertIsInstance(eval_1["per_class_ap50_95"], dict)


if __name__ == "__main__":
    unittest.main()
