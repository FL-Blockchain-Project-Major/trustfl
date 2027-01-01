"""
Client entry point (Docker / CLI).

Usage:
    python main.py [--client-id CLIENT_001] [--coordinator http://coordinator:8100]
                   [--dataset-dir /data/dataset]
                   [--images-dir /data/images] [--annotations-dir /data/ann]
                   [--epochs 1] [--max-samples 50] [--poll-interval 5]
                   [--num-clients 2] [--keys-dir /var/lib/trustfl/keys]

Environment variables (override CLI):
    FL_CLIENT_ID, FL_COORDINATOR_URL, FL_DATASET_DIR, FL_IMAGES_DIR, FL_ANNOTATIONS_DIR,
    FL_LOCAL_EPOCHS, FL_MAX_SAMPLES, FL_POLL_INTERVAL_SECONDS, FL_NUM_CLIENTS, FL_KEYS_DIR
"""

from __future__ import annotations

import argparse
import gc
import logging
import os
import re
import signal
import sys
import time
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
)
logger = logging.getLogger("client.main")

# Ensure package roots are in sys.path
_repo_root = Path(__file__).resolve().parents[2]
for _pkg in ("packages/crypto", "packages/ml_core", "packages/schemas"):
    _p = str(_repo_root / _pkg)
    if _p not in sys.path:
        sys.path.insert(0, _p)
    _app_p = f"/app/{_pkg}"
    if _app_p not in sys.path:
        sys.path.insert(0, _app_p)

from trustfl_crypto.keys import (  # noqa: E402
    ClientIdentity,
    EnvironmentIdentityKeyStore,
    FileIdentityKeyStore,
)
from trustfl_crypto.provision import MAX_PROVISIONED_CLIENTS, claim_client_identity  # noqa: E402
from trustfl_ml.dataset import (  # noqa: E402
    DatasetValidationError,
    VisDroneParser,
    resolve_and_validate_dataset,
)

from apps.client.network.agent import validate_coordinator_endpoint  # noqa: E402


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


def _validate_compose_client_slot(client_id: str, num_clients: int) -> None:
    match = re.fullmatch(r"client_(\d{3})", client_id)
    if not match:
        raise ValueError("Compose client profiles require client_001 through client_004 IDs")
    if not 1 <= num_clients <= MAX_PROVISIONED_CLIENTS:
        raise ValueError(f"Compose client count must be between 1 and {MAX_PROVISIONED_CLIENTS}")
    if int(match.group(1)) > num_clients:
        raise ValueError(
            f"{client_id} is not provisioned for configured FL_NUM_CLIENTS={num_clients}"
        )


def _validate_production_client_configuration(
    coordinator_url: str,
    ca_bundle: str | None,
) -> None:
    validate_coordinator_endpoint(
        coordinator_url,
        environment="production",
        ca_bundle=ca_bundle,
    )
    artifacts_dir = os.getenv("ZKP_ARTIFACTS_DIR", "")
    if not artifacts_dir:
        raise RuntimeError("Production clients require ZKP_ARTIFACTS_DIR")
    required_artifacts = (
        "update_commitment.wasm",
        "update_commitment.zkey",
        "verification_key.json",
    )
    missing = [name for name in required_artifacts if not (Path(artifacts_dir) / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f"Production ZKP artifacts are missing from {artifacts_dir}: {', '.join(missing)}"
        )


def _load_client_identity(
    client_id: str,
    *,
    keys_dir: str,
    identity_path: str,
    environment: str,
) -> ClientIdentity:
    if environment == "production":
        if not client_id or client_id.lower() == "auto":
            raise RuntimeError("Production clients require an explicit FL_CLIENT_ID")
        key_store = os.getenv("FL_KEY_STORE", "").lower()
        if key_store == "environment":
            return EnvironmentIdentityKeyStore().load(client_id)
        if key_store == "file":
            if not identity_path:
                raise RuntimeError("FL_KEY_STORE=file requires FL_IDENTITY_PATH in production")
            return FileIdentityKeyStore(Path(identity_path)).load(client_id)
        raise RuntimeError("Production clients require FL_KEY_STORE=file or environment")

    client_keys_dir = Path(keys_dir) / client_id
    client_keys_dir.mkdir(parents=True, exist_ok=True)
    key_path = Path(identity_path) if identity_path else client_keys_dir / "private.pem"
    return ClientIdentity.load_or_generate(client_id, key_path)


def _build_train_fn(
    images_dir: str,
    annotations_dir: str,
    epochs: int,
    max_samples: int,
    val_images_dir: str = "",
    val_annotations_dir: str = "",
    client_index: int = 0,
    num_clients: int = 1,
    model_name: str = "yolov8n",
    weights_path: str | None = None,
    weights_sha256: str | None = None,
    device: str = "cpu",
    image_size: int = 320,
    batch_size: int = 4,
    learning_rate: float = 0.01,
    pretrained: bool = False,
    allow_synthetic: bool = False,
    environment: str = "development",
) -> Any:
    """
    Build a training callable compatible with DistributedClientAgent.

    Synthetic training is disabled by default and strictly forbidden in production.
    It may only be enabled in non-production environments via explicit configuration.
    """
    env_normalized = (environment or "development").strip().lower()
    if allow_synthetic:
        if env_normalized == "production":
            raise RuntimeError("Synthetic training is forbidden when ENVIRONMENT=production.")
        logger.warning(
            "DEVELOPMENT/DEMO MODE: Using explicit synthetic training function "
            "(FL_ALLOW_SYNTHETIC_TRAINING / --allow-synthetic)."
        )

        def synthetic_train_fn(
            _round_id: int,
            global_params: list[list[float]],
            _config: dict[str, Any],
        ):
            import random

            params = global_params if global_params else [[random.gauss(0, 0.1) for _ in range(10)]]
            updated = [[v + random.gauss(0, 0.01) for v in layer] for layer in params]
            return updated, 50, {"loss": random.uniform(0.3, 0.7), "is_simulated": True}

        return synthetic_train_fn

    if not (
        images_dir
        and annotations_dir
        and Path(images_dir).is_dir()
        and Path(annotations_dir).is_dir()
    ):
        raise RuntimeError(
            "Real YOLO training requires valid images_dir and annotations_dir "
            f"(got images_dir={images_dir!r}, annotations_dir={annotations_dir!r}). "
            "Synthetic fallback is disabled."
        )

    VisDroneParser.validate_dataset(
        images_dir=images_dir,
        annotations_dir=annotations_dir,
        check_images_readable=True,
    )

    from trustfl_ml.config import TrainingConfig
    from trustfl_ml.yolo_wrapper import YOLODetector

    # Eagerly verify Ultralytics runtime and model/weights configuration at startup
    # so production clients fail closed before joining a round.
    _startup_detector = YOLODetector(
        model_name=model_name,
        num_classes=10,
        device=device,
        weights_path=weights_path,
        weights_sha256=weights_sha256,
        pretrained=pretrained,
    )
    del _startup_detector

    # Auto-detect held-out val directory if not explicitly provided
    eval_img_dir = val_images_dir
    eval_ann_dir = val_annotations_dir
    if not (eval_img_dir and Path(eval_img_dir).is_dir()):
        p_img = Path(images_dir)
        p_ann = Path(annotations_dir)
        if p_img.name == "images" and p_img.parent.name == "train":
            cand_img = p_img.parent.parent / "val" / "images"
            cand_ann = p_ann.parent.parent / "val" / "annotations"
            if cand_img.is_dir() and cand_ann.is_dir():
                eval_img_dir = str(cand_img)
                eval_ann_dir = str(cand_ann)

    def real_train_fn(
        _round_id: int,
        global_params: list[list[float]],
        config: dict[str, Any],
    ):
        model = YOLODetector(
            model_name=model_name,
            num_classes=10,
            device=device,
            weights_path=weights_path,
            weights_sha256=weights_sha256,
            pretrained=pretrained,
        )
        if global_params:
            model.set_parameters(global_params)

        has_val_img = bool(eval_img_dir and Path(eval_img_dir).is_dir())
        has_val_ann = bool(eval_ann_dir and Path(eval_ann_dir).is_dir())
        val_target_images = eval_img_dir if has_val_img else images_dir
        val_target_ann = eval_ann_dir if has_val_ann else annotations_dir

        train_cfg = TrainingConfig(
            model_name=model_name,
            weights_path=weights_path,
            weights_sha256=weights_sha256,
            pretrained=pretrained,
            epochs=int(config.get("local_epochs", epochs)),
            batch_size=int(config.get("batch_size", batch_size)),
            learning_rate=float(config.get("learning_rate", learning_rate)),
            image_size=int(config.get("image_size", image_size)),
            device=device,
        )
        train_metrics = model.train_on_dataset(
            images_dir=images_dir,
            annotations_dir=annotations_dir,
            config=train_cfg,
            max_samples=max_samples,
            client_index=client_index,
            num_clients=num_clients,
            val_images_dir=val_target_images,
            val_annotations_dir=val_target_ann,
            val_max_samples=max_samples,
        )
        # Must be the actual number of samples used, never max_samples
        num_examples = train_metrics["samples_trained"]

        eval_metrics = model.evaluate_on_dataset(
            images_dir=val_target_images,
            annotations_dir=val_target_ann,
            max_samples=max_samples,
            client_index=client_index,
            num_clients=num_clients,
            image_size=train_cfg.image_size,
            batch_size=train_cfg.batch_size,
        )
        raw_metrics = {
            "train_loss": train_metrics.get("train_loss"),
            "box_loss": train_metrics.get("box_loss"),
            "cls_loss": train_metrics.get("cls_loss"),
            "dfl_loss": train_metrics.get("dfl_loss"),
            "val_loss": eval_metrics.get("val_loss"),
            "map50": eval_metrics.get("map50"),
            "map50_95": eval_metrics.get("map50_95"),
            "precision": eval_metrics.get("precision"),
            "recall": eval_metrics.get("recall"),
            "boxes_evaluated": eval_metrics.get("boxes_evaluated"),
            "images_evaluated": eval_metrics.get("images_evaluated"),
        }
        # Only transmit finite numeric metrics over the wire; unavailable metrics stay omitted (None)
        wire_metrics = {
            k: float(v)
            for k, v in raw_metrics.items()
            if v is not None and isinstance(v, (int, float)) and not isinstance(v, bool)
        }
        updated_params = model.get_parameters()
        # Drop PyTorch/Ultralytics state before ZKP proof generation and JSON serialization
        # so small container VMs do not hold training buffers alongside upload payloads.
        del model
        gc.collect()
        return updated_params, num_examples, wire_metrics

    logger.info("Using real Ultralytics YOLO (%s) training on dataset: %s", model_name, images_dir)
    return real_train_fn


def main() -> None:
    parser = argparse.ArgumentParser(description="TrustFL Client")
    parser.add_argument("--client-id", default=_env("FL_CLIENT_ID", ""))
    parser.add_argument("--federation-id", default=_env("FL_FEDERATION_ID", "fed-default"))
    parser.add_argument("--identity-path", default=_env("FL_IDENTITY_PATH", ""))
    parser.add_argument(
        "--coordinator", default=_env("FL_COORDINATOR_URL", "http://127.0.0.1:8100")
    )
    parser.add_argument("--dataset-dir", default=_env("FL_DATASET_DIR", ""))
    parser.add_argument("--images-dir", default=_env("FL_IMAGES_DIR", ""))
    parser.add_argument("--annotations-dir", default=_env("FL_ANNOTATIONS_DIR", ""))
    parser.add_argument("--val-images-dir", default=_env("FL_VAL_IMAGES_DIR", ""))
    parser.add_argument("--val-annotations-dir", default=_env("FL_VAL_ANNOTATIONS_DIR", ""))
    parser.add_argument("--num-clients", type=int, default=_int_env("FL_NUM_CLIENTS", 2))
    parser.add_argument("--keys-dir", default=_env("FL_KEYS_DIR", "/var/lib/trustfl/keys"))
    parser.add_argument("--ca-bundle", default=_env("FL_CA_BUNDLE", ""))
    parser.add_argument("--epochs", type=int, default=_int_env("FL_LOCAL_EPOCHS", 1))
    parser.add_argument("--max-samples", type=int, default=_int_env("FL_MAX_SAMPLES", 50))
    parser.add_argument("--model-name", default=_env("FL_YOLO_MODEL", "yolov8n"))
    parser.add_argument("--weights-path", default=_env("FL_YOLO_WEIGHTS_PATH", ""))
    parser.add_argument("--weights-sha256", default=_env("FL_YOLO_WEIGHTS_SHA256", ""))
    parser.add_argument("--device", default=_env("FL_YOLO_DEVICE", "cpu"))
    parser.add_argument("--image-size", type=int, default=_int_env("FL_YOLO_IMAGE_SIZE", 320))
    parser.add_argument("--batch-size", type=int, default=_int_env("FL_YOLO_BATCH_SIZE", 4))
    parser.add_argument(
        "--learning-rate", type=float, default=_float_env("FL_YOLO_LEARNING_RATE", 0.01)
    )
    parser.add_argument(
        "--pretrained",
        action="store_true",
        default=_env("FL_YOLO_PRETRAINED", "false").lower() == "true",
    )
    parser.add_argument(
        "--allow-synthetic",
        action="store_true",
        default=_env("FL_ALLOW_SYNTHETIC_TRAINING", "false").lower() == "true",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=_float_env("FL_POLL_INTERVAL_SECONDS", 5.0),
    )
    args = parser.parse_args()

    environment = _env("ENVIRONMENT", "development").strip().lower()
    if _env("FL_COMPOSE_CLIENT_PROFILE", "false").lower() == "true":
        try:
            _validate_compose_client_slot(args.client_id, args.num_clients)
        except ValueError as exc:
            logger.error("Compose client profile configuration is invalid: %s", exc)
            sys.exit(1)

    if args.allow_synthetic and environment == "production":
        logger.error("FL_ALLOW_SYNTHETIC_TRAINING / --allow-synthetic is forbidden in production.")
        sys.exit(1)

    ca_bundle = args.ca_bundle or _env("FL_CA_BUNDLE", "")
    if environment == "production":
        try:
            _validate_production_client_configuration(args.coordinator, ca_bundle or None)
            if not args.client_id or args.client_id.lower() == "auto":
                raise RuntimeError("Production clients require an explicit FL_CLIENT_ID")
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            logger.error("Production client configuration is invalid: %s", exc)
            sys.exit(1)

    # 1. Identity acquisition (explicit vs dynamic slot claiming)
    lock_handle = None
    if not args.client_id or args.client_id.lower() == "auto":
        logger.info(
            "No static FL_CLIENT_ID provided; claiming dynamic slot from %d available in %s...",
            args.num_clients,
            args.keys_dir,
        )
        try:
            client_id, identity, lock_handle = claim_client_identity(
                keys_dir=args.keys_dir,
                num_clients=args.num_clients,
            )
        except Exception as exc:
            logger.error("Failed to claim unique client identity: %s", exc)
            sys.exit(1)
    else:
        client_id = args.client_id
        try:
            identity = _load_client_identity(
                client_id,
                keys_dir=args.keys_dir,
                identity_path=args.identity_path,
                environment=environment,
            )
        except Exception as exc:
            logger.error("Failed to load client identity: %s", exc)
            sys.exit(1)

    logger.info("Using client identity %s (public key: %s)", client_id, identity.public_key_b64)

    # 2. Dataset resolution and pre-training validation
    images_dir = args.images_dir
    annotations_dir = args.annotations_dir
    val_images_dir = args.val_images_dir
    val_annotations_dir = args.val_annotations_dir

    if args.dataset_dir:
        logger.info("Resolving and validating raw dataset root: %s", args.dataset_dir)
        try:
            ds_info = resolve_and_validate_dataset(
                args.dataset_dir,
                min_samples=1,
                check_images_readable=True,
            )
            images_dir = str(ds_info["train_images_dir"])
            annotations_dir = str(ds_info["train_annotations_dir"])
            if ds_info["val_images_dir"]:
                val_images_dir = str(ds_info["val_images_dir"])
            if ds_info["val_annotations_dir"]:
                val_annotations_dir = str(ds_info["val_annotations_dir"])

            logger.info(
                "Dataset validated successfully: %d usable samples, %d total boxes from %s",
                ds_info["stats"]["valid_pairs"],
                ds_info["stats"]["total_boxes"],
                images_dir,
            )
            logger.info(
                "NOTE: Single-host protocol demonstration: Client %s is reading shared dataset at '%s'. "
                "This topology exercises federated aggregation and verification protocols on a single host; "
                "it does not demonstrate data privacy, data isolation, or statistical heterogeneity of independent client data owners.",
                client_id,
                args.dataset_dir,
            )
        except DatasetValidationError as exc:
            logger.error("Dataset validation failed on '%s': %s", args.dataset_dir, exc)
            sys.exit(1)
    elif images_dir and annotations_dir:
        try:
            stats = VisDroneParser.validate_dataset(
                images_dir,
                annotations_dir,
                check_images_readable=True,
            )
            logger.info(
                "Explicit images/annotations validated: %d valid pairs.", stats["valid_pairs"]
            )
        except DatasetValidationError as exc:
            logger.error(
                "Dataset validation failed on (%s, %s): %s", images_dir, annotations_dir, exc
            )
            sys.exit(1)

    client_idx = 0
    match = re.search(r"(\d+)", client_id)
    if match:
        client_idx = max(0, int(match.group(1)) - 1)

    if not args.allow_synthetic and not (args.dataset_dir or (images_dir and annotations_dir)):
        logger.error(
            "Dataset is required: provide --dataset-dir (FL_DATASET_DIR) or both "
            "--images-dir and --annotations-dir. Synthetic training is disabled."
        )
        sys.exit(1)

    try:
        train_fn = _build_train_fn(
            images_dir,
            annotations_dir,
            args.epochs,
            args.max_samples,
            val_images_dir=val_images_dir,
            val_annotations_dir=val_annotations_dir,
            client_index=client_idx,
            num_clients=args.num_clients,
            model_name=args.model_name,
            weights_path=args.weights_path or None,
            weights_sha256=args.weights_sha256 or None,
            device=args.device,
            image_size=args.image_size,
            batch_size=args.batch_size,
            learning_rate=args.learning_rate,
            pretrained=args.pretrained,
            allow_synthetic=args.allow_synthetic,
            environment=environment,
        )
    except Exception as exc:
        logger.error("Failed to initialize client training pipeline: %s", exc)
        sys.exit(1)

    from apps.client.network.agent import DistributedClientAgent

    agent = DistributedClientAgent(
        client_id=client_id,
        coordinator_url=args.coordinator,
        train_fn=train_fn,
        poll_interval=args.poll_interval,
        connection_timeout_seconds=_float_env("FL_CONNECTION_TIMEOUT_SECONDS", 60.0),
        outage_tolerance_seconds=_float_env("FL_COORDINATOR_OUTAGE_TOLERANCE_SECONDS", 600.0),
        federation_id=args.federation_id,
        identity=identity,
        ca_bundle=ca_bundle or None,
    )

    def _shutdown(signum, _frame):  # noqa: ANN001
        logger.info("Signal %d received — stopping client %s.", signum, client_id)
        agent.stop()
        if lock_handle is not None:
            try:
                lock_handle.close()
            except Exception:
                pass
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    agent.start_background_loop()
    if not agent.is_registered:
        logger.error("Client %s failed to register; exiting nonzero.", client_id)
        if lock_handle is not None:
            try:
                lock_handle.close()
            except Exception:
                pass
        sys.exit(1)

    logger.info("Client %s connected and registered with %s", client_id, args.coordinator)

    while not agent._stop_event.is_set():
        time.sleep(1)

    logger.info("Client %s stopped.", client_id)
    if lock_handle is not None:
        try:
            lock_handle.close()
        except Exception:
            pass

    if agent.failed or not agent.is_registered:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
