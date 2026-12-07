"""
Phase 2 unit and integration regression tests for real YOLO dataset conversion,
pretrained weight provenance & class adaptation, FedAvg parameter propagation,
deterministic reproducibility, and evaluation integrity (100% offline-capable).
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image
from trustfl_core.flower_app import ClientApp
from trustfl_ml.config import ClientNodeConfig, DatasetConfig, TrainingConfig
from trustfl_ml.dataset import VisDroneParser
from trustfl_ml.yolo_wrapper import (
    KNOWN_WEIGHT_SHA256,
    YOLODetector,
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


if __name__ == "__main__":
    unittest.main()
