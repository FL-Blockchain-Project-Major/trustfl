"""
Opt-in real VisDrone federated vs centralized YOLOv8n acceptance test.

Run explicitly on a CPU/GPU node with genuine VisDrone images present:
  TRUSTFL_RUN_REAL_VISDRONE=1 .venv/bin/pytest tests/integration/distributed/test_visdrone_acceptance.py -v -s
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from trustfl_ml.yolo_wrapper import KNOWN_WEIGHT_SHA256

from scripts.run_yolo_fl import main as run_yolo_fl_main

_RAW_IMAGES = Path("datasets/raw/visdrone/images")
_RAW_ANNOTATIONS = Path("datasets/raw/visdrone/annotations")
_ENABLED = os.getenv("TRUSTFL_RUN_REAL_VISDRONE") == "1"


@unittest.skipUnless(
    _ENABLED and _RAW_IMAGES.is_dir() and _RAW_ANNOTATIONS.is_dir(),
    "Set TRUSTFL_RUN_REAL_VISDRONE=1 with datasets/raw/visdrone present to run real VisDrone acceptance",
)
class TestRealVisDroneAcceptance(unittest.TestCase):
    def test_real_visdrone_federated_beats_untrained_and_tracks_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            evidence_file = Path(
                os.getenv(
                    "TRUSTFL_PHASE2_EVIDENCE_PATH",
                    "docs/phase12-yolo-validation-evidence.json",
                )
            )
            parts_dir = tmp_path / "partitions"

            run_yolo_fl_main(
                [
                    "--rounds",
                    os.getenv("FL_NUM_ROUNDS", "6"),
                    "--local-epochs",
                    os.getenv("FL_LOCAL_EPOCHS", "3"),
                    "--samples-per-client",
                    os.getenv("FL_SAMPLES_PER_CLIENT", "0"),
                    "--val-samples",
                    os.getenv("FL_VAL_SAMPLES", "82"),
                    "--test-samples",
                    os.getenv("FL_TEST_SAMPLES", "82"),
                    "--image-size",
                    os.getenv("FL_YOLO_IMAGE_SIZE", "416"),
                    "--batch-size",
                    os.getenv("FL_YOLO_BATCH_SIZE", "8"),
                    "--lr",
                    os.getenv("FL_LEARNING_RATE", "0.008"),
                    "--optimizer",
                    os.getenv("FL_OPTIMIZER", "SGD"),
                    "--partitions-dir",
                    str(parts_dir),
                    "--output-json",
                    str(evidence_file),
                ]
            )

            data = json.loads(evidence_file.read_text(encoding="utf-8"))
            self.assertFalse(data["is_simulated"])
            self.assertTrue(data["dataset"]["train_val_disjoint_verified"])
            self.assertTrue(data["dataset"]["train_val_test_disjoint_verified"])
            self.assertTrue(data["dataset"]["test_partition_present"])
            self.assertFalse(data["dataset"]["test_partition_used_for_training_or_selection"])
            self.assertTrue(
                data["test_evaluations"]["protocol"]["evaluated_after_all_training"]
            )
            self.assertFalse(
                data["test_evaluations"]["protocol"]["used_for_training_or_model_selection"]
            )
            self.assertEqual(
                data["validation_protocol"]["images_evaluated"],
                data["dataset"]["held_out_val_samples"],
            )
            self.assertEqual(
                data["validation_protocol"]["split_sha256"],
                data["dataset"]["splits"]["global_val"]["combined_sha256"],
            )
            test_sha256 = data["test_evaluations"]["protocol"]["split_sha256"]
            self.assertEqual(
                test_sha256,
                data["dataset"]["splits"]["global_test"]["combined_sha256"],
            )
            for baseline in ("initial_pretrained", "centralized", "federated_final"):
                test_result = data["test_evaluations"][baseline]
                self.assertIsNotNone(test_result)
                self.assertEqual(
                    test_result["images_evaluated"],
                    data["dataset"]["held_out_test_samples"],
                )
                self.assertEqual(
                    len(test_result["per_class_ap50"]),
                    10,
                )
                self.assertEqual(
                    len(test_result["per_class_ap50_95"]),
                    10,
                )
            self.assertEqual(
                data["model_provenance"]["weights_sha256"],
                KNOWN_WEIGHT_SHA256["yolov8n.pt"],
            )
            self.assertEqual(
                data["model_provenance"]["weight_adaptation"]["class_mapping"]["car"],
                "car",
            )
            self.assertGreater(
                data["model_provenance"]["weight_adaptation"][
                    "class_head_output_tensors_transferred"
                ],
                0,
            )
            self.assertIn(
                "people",
                data["model_provenance"]["weight_adaptation"]["unmapped_target_classes"],
            )

            init_map50 = data["initial_baseline"]["map50"]
            cent_map50 = data["centralized_baseline"]["eval_metrics"]["map50"]
            final_round = data["round_evidence"][-1]
            final_map50 = final_round["global_eval"]["map50"]

            self.assertGreater(cent_map50, init_map50)
            self.assertGreater(final_map50, init_map50)
            self.assertGreater(final_map50, 0.01)
            self.assertGreater(data["parameter_l1_delta"], 0.0)
            self.assertGreater(len(final_round["global_eval"]["per_class_map50"]), 0)


if __name__ == "__main__":
    unittest.main()
