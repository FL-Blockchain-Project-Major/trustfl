#!/usr/bin/env python3
"""
Reproducible real-workload benchmark and evidence generator for TrustFL Phase 2.

Runs:
  1. Disjoint VisDrone train / held-out global_val partitioning
  2. Initial pretrained global model evaluation on global_val
  3. Centralized baseline training on the union of client train splits
  4. Federated YOLOv8n training via Flower ClientApp / ServerApp / FedAvg
  5. Per-round global model evaluation on the identical held-out global_val split
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import sys
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import torch
import ultralytics
from trustfl_core.flower_app import ClientApp
from trustfl_ml.config import ClientNodeConfig, DatasetConfig, TrainingConfig
from trustfl_ml.yolo_wrapper import KNOWN_WEIGHT_SHA256, YOLOModelWrapper, compute_file_sha256

from apps.client.yolo_client import TrustFLYOLOClient
from apps.coordinator.coordinator import create_server_app


def _fmt_metric(val: float | None, fmt: str = ".4f") -> str:
    if val is None:
        return "N/A"
    return format(val, fmt)


def _resolve_weights_source(
    model_name: str,
    weights_path: str | None,
    pretrained: bool,
) -> tuple[str | None, bool, str | None]:
    """Resolve provisioned weight path and verify expected SHA-256 digest when available."""
    if weights_path:
        path = Path(weights_path)
        sha = compute_file_sha256(path)
        return str(path), True, sha

    if not pretrained:
        return None, False, None

    pt_filename = model_name if model_name.endswith(".pt") else f"{model_name}.pt"
    candidate_paths = [
        Path.home() / ".cache" / "trustfl" / pt_filename,
        Path("/tmp") / f"trustfl_{pt_filename}",
        Path(pt_filename),
    ]
    for cand in candidate_paths:
        if cand.is_file():
            sha = compute_file_sha256(cand)
            expected = KNOWN_WEIGHT_SHA256.get(pt_filename)
            if expected and sha != expected:
                raise ValueError(
                    f"Cached weights checksum mismatch for {cand}: {sha} != {expected}"
                )
            return str(cand), True, sha

    return None, True, KNOWN_WEIGHT_SHA256.get(pt_filename)


def _l1_l2_delta(
    current: list[list[float]], baseline: list[list[float]]
) -> tuple[float, float]:
    l1 = 0.0
    l2_sq = 0.0
    for layer_c, layer_b in zip(current, baseline, strict=True):
        for c_val, b_val in zip(layer_c, layer_b, strict=True):
            diff = c_val - b_val
            l1 += abs(diff)
            l2_sq += diff * diff
    return round(l1, 6), round(math.sqrt(l2_sq), 6)


def _directory_sha256(directory: Path) -> tuple[str, int]:
    if not directory.is_dir():
        raise FileNotFoundError(f"Dataset directory not found: {directory}")
    files = sorted(path for path in directory.rglob("*") if path.is_file())
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest(), len(files)


def _split_provenance(images_dir: Path, annotations_dir: Path) -> dict[str, Any]:
    images_sha256, image_count = _directory_sha256(images_dir)
    annotations_sha256, annotation_count = _directory_sha256(annotations_dir)
    combined = hashlib.sha256(
        f"images:{images_sha256}\nannotations:{annotations_sha256}".encode()
    ).hexdigest()
    return {
        "images_sha256": images_sha256,
        "image_count": image_count,
        "annotations_sha256": annotations_sha256,
        "annotation_count": annotation_count,
        "combined_sha256": combined,
    }


def _ensure_clean_partitions(
    *,
    raw_images: Path,
    raw_annotations: Path,
    partitions_base: Path,
    num_clients: int,
    samples_per_client: int,
    held_out_val_samples: int,
    seed: int,
    force_repartition: bool,
) -> dict[str, Any]:
    from datasets.tools.visdrone_prep.prepare import partition_dataset

    manifest_path = partitions_base / "dataset_manifest.json"
    needs_build = force_repartition or not manifest_path.is_file()
    if not needs_build:
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            clients_meta = existing.get("clients", {})
            needs_build = (
                existing.get("seed") != seed
                or existing.get("num_clients") != num_clients
                or existing.get("held_out_val_samples") != held_out_val_samples
                or len(clients_meta) != num_clients
                or any(
                    meta.get("train_samples") != samples_per_client
                    for meta in clients_meta.values()
                )
            )
        except (OSError, ValueError):
            needs_build = True

    if needs_build:
        if partitions_base.exists():
            shutil.rmtree(partitions_base)
        manifest = partition_dataset(
            images_dir=raw_images,
            annotations_dir=raw_annotations,
            output_dir=partitions_base,
            num_clients=num_clients,
            samples_per_client=samples_per_client,
            seed=seed,
            held_out_val_samples=held_out_val_samples,
        )
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # Verify strict train/val separation (zero data leakage)
    val_names = {
        p.name for p in (partitions_base / "global_val" / "images").iterdir() if p.is_file()
    }
    seen_train: set[str] = set()
    for cid, meta in manifest["clients"].items():
        train_names = {p.name for p in Path(meta["train_images_dir"]).iterdir() if p.is_file()}
        overlap_val = train_names & val_names
        if overlap_val:
            raise RuntimeError(f"Data leakage detected between {cid} train and global_val: {overlap_val}")
        overlap_clients = train_names & seen_train
        if overlap_clients:
            raise RuntimeError(f"Duplicate samples across client partitions: {overlap_clients}")
        seen_train |= train_names

    centralized_names = {
        path.name for path in Path(manifest["centralized_train"]["images_dir"]).iterdir()
        if path.is_file()
    }
    if centralized_names != seen_train:
        raise RuntimeError("Centralized training split is not the exact union of client splits")

    return manifest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TrustFL Phase 2 Real YOLO FL Benchmark")
    parser.add_argument("--model", default=os.getenv("FL_YOLO_MODEL", "yolov8n"))
    parser.add_argument("--weights-path", default=os.getenv("FL_YOLO_WEIGHTS_PATH") or None)
    parser.add_argument("--weights-sha256", default=os.getenv("FL_YOLO_WEIGHTS_SHA256") or None)
    parser.add_argument(
        "--no-pretrained",
        action="store_true",
        default=os.getenv("FL_YOLO_PRETRAINED", "true").lower() in {"0", "false", "no"},
    )
    parser.add_argument("--device", default=os.getenv("FL_YOLO_DEVICE", "cpu"))
    parser.add_argument("--rounds", type=int, default=int(os.getenv("FL_NUM_ROUNDS", "6")))
    parser.add_argument("--local-epochs", type=int, default=int(os.getenv("FL_LOCAL_EPOCHS", "3")))
    parser.add_argument("--samples-per-client", type=int, default=int(os.getenv("FL_SAMPLES_PER_CLIENT", "50")))
    parser.add_argument("--val-samples", type=int, default=int(os.getenv("FL_VAL_SAMPLES", "50")))
    parser.add_argument("--image-size", type=int, default=int(os.getenv("FL_YOLO_IMAGE_SIZE", "416")))
    parser.add_argument("--batch-size", type=int, default=int(os.getenv("FL_YOLO_BATCH_SIZE", "8")))
    parser.add_argument("--lr", type=float, default=float(os.getenv("FL_LEARNING_RATE", "0.008")))
    parser.add_argument("--optimizer", default=os.getenv("FL_OPTIMIZER", "SGD"))
    parser.add_argument("--seed", type=int, default=int(os.getenv("FL_SEED", "42")))
    parser.add_argument("--num-clients", type=int, default=3)
    parser.add_argument("--partitions-dir", default="datasets/processed/phase2_visdrone")
    parser.add_argument("--output-json", default="tests/output/yolo_fl_evidence.json")
    parser.add_argument("--repartition", action="store_true")
    parser.add_argument("--skip-centralized", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    print("======================================================================")
    print("TrustFL Phase 2: Federated Ultralytics YOLO on VisDrone Dataset")
    print("======================================================================")

    pretrained_flag = not args.no_pretrained
    resolved_weights, use_pretrained, resolved_sha256 = _resolve_weights_source(
        args.model, args.weights_path, pretrained_flag
    )
    expected_sha256 = args.weights_sha256 or resolved_sha256

    partitions_base = Path(args.partitions_dir)
    manifest = _ensure_clean_partitions(
        raw_images=Path("datasets/raw/visdrone/images"),
        raw_annotations=Path("datasets/raw/visdrone/annotations"),
        partitions_base=partitions_base,
        num_clients=args.num_clients,
        samples_per_client=args.samples_per_client,
        held_out_val_samples=args.val_samples,
        seed=args.seed,
        force_repartition=args.repartition,
    )

    global_val_img = Path(manifest["global_val"]["images_dir"])
    global_val_ann = Path(manifest["global_val"]["annotations_dir"])
    centralized_img = Path(manifest["centralized_train"]["images_dir"])
    centralized_ann = Path(manifest["centralized_train"]["annotations_dir"])
    split_provenance = {
        "global_val": _split_provenance(global_val_img, global_val_ann),
        "centralized_train": _split_provenance(centralized_img, centralized_ann),
        "clients": {
            cid: _split_provenance(Path(meta["train_images_dir"]), Path(meta["train_annotations_dir"]))
            for cid, meta in manifest["clients"].items()
        },
    }
    raw_images = Path("datasets/raw/visdrone/images")
    raw_annotations = Path("datasets/raw/visdrone/annotations")
    source_provenance = {
        "images_sha256": _directory_sha256(raw_images)[0],
        "annotations_sha256": _directory_sha256(raw_annotations)[0],
    }
    manifest_path = partitions_base / "dataset_manifest.json"

    client_ids = [f"client_{i}" for i in range(args.num_clients)]
    client_training_configs: dict[str, dict[str, Any]] = {}
    base_training_cfg = TrainingConfig(
        model_name=args.model,
        weights_path=resolved_weights,
        weights_sha256=expected_sha256,
        pretrained=use_pretrained,
        epochs=args.local_epochs,
        batch_size=args.batch_size,
        learning_rate=args.lr,
        lrf=1.0,
        warmup_epochs=0.0,
        warmup_bias_lr=args.lr,
        image_size=args.image_size,
        device=args.device,
        seed=args.seed,
        optimizer=args.optimizer,
        conf_threshold=0.001,
        iou_threshold=0.6,
    )

    client_configs: dict[str, ClientNodeConfig] = {}
    for idx, cid in enumerate(client_ids):
        c_meta = manifest["clients"][cid]
        c_cfg = TrainingConfig(
            model_name=base_training_cfg.model_name,
            weights_path=base_training_cfg.weights_path,
            weights_sha256=base_training_cfg.weights_sha256,
            pretrained=base_training_cfg.pretrained,
            epochs=base_training_cfg.epochs,
            batch_size=base_training_cfg.batch_size,
            learning_rate=base_training_cfg.learning_rate,
            lrf=base_training_cfg.lrf,
            warmup_epochs=base_training_cfg.warmup_epochs,
            warmup_bias_lr=base_training_cfg.warmup_bias_lr,
            image_size=base_training_cfg.image_size,
            device=base_training_cfg.device,
            seed=args.seed + idx,
            optimizer=base_training_cfg.optimizer,
            conf_threshold=base_training_cfg.conf_threshold,
            iou_threshold=base_training_cfg.iou_threshold,
        )
        client_configs[cid] = ClientNodeConfig(
            client_id=cid,
            federation_id="fed_visdrone_drone_surveillance",
            dataset_config=DatasetConfig(
                images_dir=c_meta["train_images_dir"],
                annotations_dir=c_meta["train_annotations_dir"],
                val_images_dir=str(global_val_img),
                val_annotations_dir=str(global_val_ann),
                max_samples=args.samples_per_client,
                val_max_samples=args.val_samples,
                num_classes=10,
            ),
            training_config=c_cfg,
            model_version=f"mod_{args.model}_visdrone_v2",
        )
        client_training_configs[cid] = c_cfg.to_dict()

    def client_fn(cid: str) -> TrustFLYOLOClient:
        return TrustFLYOLOClient(client_configs[cid])

    client_app = ClientApp(client_fn=client_fn)

    # 1. Initialize Global Model & Evaluate Initial Pretrained Baseline
    global_model = YOLOModelWrapper(
        model_name=args.model,
        num_classes=10,
        seed=args.seed,
        device=args.device,
        weights_path=resolved_weights,
        weights_sha256=expected_sha256,
        pretrained=use_pretrained,
    )
    initial_params = global_model.get_parameters()
    initial_hash = global_model.parameter_hash()

    print(
        f"\nInitialized Global {args.model} ({global_model.parameter_count():,} floats, "
        f"{len(initial_params)} tensors, hash={initial_hash[:16]}...)"
    )
    print(f"Pretrained weights: {resolved_weights or args.model} (sha256={expected_sha256})")

    t_init = time.monotonic()
    initial_eval = global_model.evaluate_on_dataset(
        images_dir=global_val_img,
        annotations_dir=global_val_ann,
        max_samples=args.val_samples,
        image_size=args.image_size,
        batch_size=args.batch_size,
        conf_threshold=0.001,
        iou_threshold=0.6,
    )
    print(
        f"\n[Initial Baseline | Round 0] eval={initial_eval['images_evaluated']} imgs "
        f"({initial_eval['boxes_evaluated']} boxes) in {time.monotonic() - t_init:.1f}s -> "
        f"mAP50={_fmt_metric(initial_eval['map50'])}, "
        f"mAP50-95={_fmt_metric(initial_eval['map50_95'])}, "
        f"P={_fmt_metric(initial_eval['precision'])}, "
        f"R={_fmt_metric(initial_eval['recall'])}"
    )

    # 2. Centralized Baseline (same train union, total epochs = rounds * local_epochs)
    centralized_baseline: dict[str, Any] | None = None
    if not args.skip_centralized:
        total_centralized_epochs = args.rounds * args.local_epochs
        t_cent = time.monotonic()
        cent_model = YOLOModelWrapper(
            model_name=args.model,
            num_classes=10,
            seed=args.seed,
            device=args.device,
            weights_path=resolved_weights,
            weights_sha256=expected_sha256,
            pretrained=use_pretrained,
        )
        cent_cfg = TrainingConfig(
            model_name=args.model,
            weights_path=resolved_weights,
            weights_sha256=expected_sha256,
            pretrained=use_pretrained,
            epochs=total_centralized_epochs,
            batch_size=args.batch_size,
            learning_rate=args.lr,
            lrf=0.1,
            warmup_epochs=1.0,
            warmup_bias_lr=args.lr,
            image_size=args.image_size,
            device=args.device,
            seed=args.seed,
            optimizer=args.optimizer,
            conf_threshold=0.001,
            iou_threshold=0.6,
        )
        centralized_training_config = cent_cfg.to_dict()
        cent_train_metrics = cent_model.train_on_dataset(
            images_dir=centralized_img,
            annotations_dir=centralized_ann,
            config=cent_cfg,
            max_samples=args.num_clients * args.samples_per_client,
            val_images_dir=global_val_img,
            val_annotations_dir=global_val_ann,
            val_max_samples=args.val_samples,
        )
        cent_eval = cent_model.evaluate_on_dataset(
            images_dir=global_val_img,
            annotations_dir=global_val_ann,
            max_samples=args.val_samples,
            image_size=args.image_size,
            batch_size=args.batch_size,
            conf_threshold=0.001,
            iou_threshold=0.6,
        )
        cent_elapsed = round(time.monotonic() - t_cent, 2)
        centralized_baseline = {
            "epochs": total_centralized_epochs,
            "train_samples": cent_train_metrics["samples_trained"],
            "train_boxes": cent_train_metrics["total_boxes"],
            "train_metrics": cent_train_metrics,
            "eval_metrics": cent_eval,
            "elapsed_seconds": cent_elapsed,
        }
        print(
            f"[Centralized Baseline | {total_centralized_epochs} ep on {cent_train_metrics['samples_trained']} imgs] "
            f"in {cent_elapsed:.1f}s -> "
            f"mAP50={_fmt_metric(cent_eval['map50'])}, "
            f"mAP50-95={_fmt_metric(cent_eval['map50_95'])}, "
            f"P={_fmt_metric(cent_eval['precision'])}, "
            f"R={_fmt_metric(cent_eval['recall'])}"
        )

    # 3. Federated Rounds + Held-Out Global Model Evaluation per Round
    server_app = create_server_app(
        num_rounds=args.rounds,
        fraction_fit=1.0,
        fraction_evaluate=1.0,
        min_fit_clients=min(args.num_clients, 2),
        random_seed=args.seed,
        initial_parameters=initial_params,
    )

    print(
        f"\nExecuting {args.rounds} Federated Rounds ({args.num_clients} clients x "
        f"{args.samples_per_client} imgs, {args.local_epochs} local ep/round)..."
    )

    round_evidence: list[dict[str, Any]] = []
    t_fed_start = time.monotonic()
    for r in range(1, args.rounds + 1):
        t_rnd = time.monotonic()
        round_summary = server_app.fit_round(
            server_round=r,
            client_app=client_app,
            client_ids=client_ids,
        )
        # Update standalone global evaluator with the exact post-FedAvg parameters
        global_model.set_parameters(server_app.parameters)
        global_eval = global_model.evaluate_on_dataset(
            images_dir=global_val_img,
            annotations_dir=global_val_ann,
            max_samples=args.val_samples,
            image_size=args.image_size,
            batch_size=args.batch_size,
            conf_threshold=0.001,
            iou_threshold=0.6,
        )
        l1_delta, l2_delta = _l1_l2_delta(server_app.parameters, initial_params)
        rnd_elapsed = round(time.monotonic() - t_rnd, 2)

        round_record = {
            "round": r,
            "model_version": f"v{r}_{global_eval['model_sha256'][:12]}",
            "model_sha256": global_eval["model_sha256"],
            "successful_clients": round_summary["fit_metrics"]["num_successful_clients"],
            "expected_clients": len(client_ids),
            "samples_processed": round_summary["fit_metrics"]["total_examples"],
            "fit_metrics": round_summary["fit_metrics"],
            "client_eval_aggregate": round_summary.get("eval_metrics", {}),
            "global_eval": global_eval,
            "parameter_l1_delta_from_init": l1_delta,
            "parameter_l2_delta_from_init": l2_delta,
            "elapsed_seconds": rnd_elapsed,
        }
        round_evidence.append(round_record)

        print(
            f"[Federated Round {r}/{args.rounds}] "
            f"clients={round_record['successful_clients']}/{len(client_ids)}, "
            f"samples={round_record['samples_processed']}, "
            f"train_loss={_fmt_metric(round_summary['fit_metrics'].get('train_loss'))}, "
            f"mAP50={_fmt_metric(global_eval['map50'])}, "
            f"mAP50-95={_fmt_metric(global_eval['map50_95'])}, "
            f"P={_fmt_metric(global_eval['precision'])}, "
            f"R={_fmt_metric(global_eval['recall'])}, "
            f"L1={l1_delta:.1f}, time={rnd_elapsed:.1f}s"
        )

    final_l1, final_l2 = _l1_l2_delta(server_app.parameters, initial_params)
    out_file = Path(args.output_json)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    evidence_data = {
        "phase": "phase2-real-yolo-fl",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "is_simulated": False,
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "processor": platform.processor() or platform.machine(),
            "cpu_count": os.cpu_count(),
            "torch": torch.__version__,
            "ultralytics": ultralytics.__version__,
            "dependencies": {
                name: version(name)
                for name in ("numpy", "torch", "torchvision", "ultralytics", "Pillow", "opencv-python")
            },
            "device": args.device,
            "cuda_available": torch.cuda.is_available(),
            "cuda_device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        },
        "model_provenance": {
            "model_name": args.model,
            "weights_filename": Path(resolved_weights).name if resolved_weights else None,
            "pretrained": use_pretrained,
            "weights_sha256": expected_sha256,
            "weight_adaptation": global_model.weight_adaptation,
            "parameter_count": global_model.parameter_count(),
            "tensor_count": len(initial_params),
            "initial_model_hash": initial_hash,
            "final_model_hash": round_evidence[-1]["model_sha256"] if round_evidence else initial_hash,
        },
        "dataset": {
            "name": "VisDrone",
            "source": source_provenance,
            "manifest_sha256": compute_file_sha256(manifest_path),
            "splits": split_provenance,
            "seed": args.seed,
            "num_clients": args.num_clients,
            "samples_per_client": args.samples_per_client,
            "held_out_val_samples": args.val_samples,
            "train_val_disjoint_verified": True,
            "test_partition_present": False,
            "test_partition_used": False,
        },
        "training_config": base_training_cfg.to_dict(),
        "centralized_training_config": centralized_training_config if centralized_baseline else None,
        "client_training_configs": client_training_configs,
        "dataset_limits": {
            "train_samples_per_client": args.samples_per_client,
            "centralized_train_samples": args.num_clients * args.samples_per_client,
            "validation_samples": args.val_samples,
        },
        "seeds": {
            "dataset": args.seed,
            "global_model": args.seed,
            "centralized_model": args.seed,
            "client_models": {
                cid: args.seed + idx for idx, cid in enumerate(client_ids)
            },
        },
        "validation_protocol": {
            "split": "global_val",
            "same_held_out_split_for_all_baselines": True,
            "images_evaluated": initial_eval["images_evaluated"],
            "split_sha256": split_provenance["global_val"]["combined_sha256"],
        },
        "rounds_executed": args.rounds,
        "clients": client_ids,
        "initial_baseline": initial_eval,
        "centralized_baseline": centralized_baseline,
        "round_evidence": round_evidence,
        "parameter_l1_delta": final_l1,
        "parameter_l2_delta": final_l2,
        "total_federated_elapsed_seconds": round(time.monotonic() - t_fed_start, 2),
    }
    out_file.write_text(json.dumps(evidence_data, indent=2), encoding="utf-8")
    print(f"\nEvidence saved to: {out_file}")
    print("======================================================================")


if __name__ == "__main__":
    main()
