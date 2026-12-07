# TrustFL Real YOLO Federated Training & Validation Report (Phase 2)

> **Status**: Verified with real VisDrone images, pretrained `yolov8n.pt` weights, non-overlapping client partitions, a disjoint held-out validation split, and a centralized baseline. Replaces the earlier report that recorded `0.0000` detection metrics.

## 1. Root Causes of Previous Zero Validation Metrics (`0.0000`)

An audit of the training, dataset, serialization, and evaluation pipelines identified six distinct defects behind the earlier zero metrics:

1. **Random-weight initialization (`pretrained=False`) with under-budget training**: `scripts/run_yolo_fl.py` initialized YOLOv8n from scratch (random weights) and trained for only 2 rounds x 1 local epoch on 20 images/client (`imgsz=320`), which is insufficient for an object detector to emit valid VisDrone predictions.
2. **Broken class-count adaptation when loading COCO checkpoints**: `YOLODetector._load_yolo_model()` passed `weights_path` directly to `YOLO(weights_path)` without adapting `nc`. Loading COCO-pretrained `yolov8n.pt` (`nc=80`) failed `load_state_dict(..., strict=True)` once Ultralytics rebuilt the `nc=10` `Detect` head, and omitted dataset `names` (preventing COCO-to-VisDrone class-head remapping for shared classes `car`, `truck`, `bus`, `bicycle`).
3. **Aggressive `AdamW` & stateless warmup defaults across FL rounds**: `TrainingConfig` defaulted to `optimizer="AdamW", learning_rate=0.01`, while `YOLODetector.train_on_dataset()` omitted `warmup_epochs`, `warmup_bias_lr`, and `lrf`. Every short FL round inherited Ultralytics' `warmup_epochs=3.0` and `warmup_bias_lr=0.1` alongside `lrf=0.01` cosine decay, causing parameter instability (`L1` delta explosion and Round 2 collapse) and premature decay.
4. **Silent 20-sample / 15-sample truncation in `TrustFLYOLOClient`**: `TrustFLYOLOClient.fit()` omitted `max_samples` when calling `train_on_dataset` and `evaluate_on_dataset`, silently discarding samples whenever a client partition held more than 20 training images (`60` instead of `150` total samples processed).
5. **Independent center/width clamping for edge bounding boxes**: `VisDroneParser.parse_annotation_line()` clamped `(x_center, w_norm)` and `(y_center, h_norm)` independently instead of clipping corner coordinates `[x1, y1, x2, y2]` to image bounds `[0, img_w] x [0, img_h]` before normalizing.
6. **Flawed validation protocol**: Validation ran on each client's local 4-image split with `conf_threshold=0.25` (truncating precision-recall curves during early training), lacked an initial pretrained baseline, and lacked a centralized baseline on the same held-out evaluation split.

## 2. Reproducible Environment & Provenance

- **Command**:
  ```bash
  PYTHONPATH=packages/ml_core:packages/fl_core:packages/crypto:packages/schemas:. \
    .venv/bin/python scripts/run_yolo_fl.py --repartition
  ```
- **Opt-in Real VisDrone Acceptance Test**:
  ```bash
  TRUSTFL_RUN_REAL_VISDRONE=1 PYTHONPATH=packages/ml_core:packages/fl_core:packages/crypto:packages/schemas:. \
    .venv/bin/pytest tests/integration/distributed/test_visdrone_acceptance.py -v -s
  ```
- **Hardware & Software Versions** (from `tests/output/yolo_fl_evidence.json`):
  - **Platform**: `Linux-7.0.0-43-generic-x86_64-with-glibc2.43` (12th Gen Intel Core i7-1255U, 12 CPU threads, CPU execution)
  - **Python**: `3.11.16`
  - **PyTorch**: `2.15.0+cpu`
  - **Ultralytics**: `8.4.219`
- **Model Provenance**:
  - **Architecture**: Ultralytics `YOLOv8n` (`nc=10`, 298 floating-point state_dict tensors, `3,150,782` serialized floats; `3,134,894` fused evaluation parameters)
  - **Pretrained Checkpoint**: COCO `yolov8n.pt` (`sha256: f59b3d833e2ff32e194b5bb8e08d211dc7c5bdf144b90d2c8412c47ccfc83b36`)
  - **Initial Global Parameter Hash**: `ad56a93a7a2dabaa038224b630aaf24e4f7c726db7a4860cdb1bb73644dcba52`
  - **Aggregation Strategy**: Exact sample-weighted FedAvg across all 298 floating-point `state_dict` tensors (`trainable` parameters plus BatchNorm `running_mean`/`running_var` buffers); integer buffers (`bn.num_batches_tracked`) remain local.
- **Dataset Split Provenance (VisDrone)**:
  - **Source**: `datasets/raw/visdrone` (`548` validated image-annotation pairs, `38,759` bounding boxes across 10 VisDrone classes)
  - **Partitions (`seed=42`)**: `global_val` = `50` held-out images (`3,796` ground-truth boxes), `3` disjoint clients x `50` training images (`150` total training images, `10,505` boxes), `centralized_train` = exact union of all 3 clients (`150` images). Zero train/val or cross-client overlap verified at runtime.

## 3. Training & Evaluation Configuration

- **Image size**: `416x416` (`batch_size=8`, `device="cpu"`, `seed=42`, `amp=False`)
- **Optimizer**: `SGD` (`learning_rate=0.008`, `momentum=0.937`, `weight_decay=0.0005`)
  - Federated rounds: `6` rounds x `3` local epochs (`18` local epochs/client), `lrf=1.0`, `warmup_epochs=0.0`, `warmup_bias_lr=0.008`
  - Centralized baseline: `18` epochs on all `150` training images, `lrf=0.1`, `warmup_epochs=1.0`, `warmup_bias_lr=0.008`
- **Evaluation Protocol**: Held-out `global_val` (`50` images, `3,796` boxes), `conf_threshold=0.001`, `iou_threshold=0.6`, evaluating both the initial pretrained model (`Round 0`), centralized baseline, and the post-FedAvg global model after every round (`eval_model.pt` copy).

## 4. Measured Results (`global_val`: 50 Images / 3,796 Boxes)

| Model / Stage | Clients / Samples | Train Loss (`box/cls/dfl`) | mAP50 | mAP50-95 | Precision | Recall | L1 Parameter Delta | Global Model Hash (Prefix) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Initial Baseline (Round 0)** | Pretrained COCO->VisDrone | N/A | `0.0484` | `0.0292` | `0.3060` | `0.0634` | `0.0` | `ad56a93a7a2d` |
| **Centralized Baseline (18 ep)** | 1 node / 150 imgs | `4.9107` (`2.23/1.75/0.93`) | `0.0880` | `0.0474` | `0.3577` | `0.1345` | — | `b247801ff41c` |
| **Federated Round 1** | 3/3 clients / 150 imgs | `6.1649` (`2.13/2.93/1.11`) | `0.0328` | `0.0170` | `0.0571` | `0.0743` | `258.10` | `ffffcb9c4487` |
| **Federated Round 2** | 3/3 clients / 150 imgs | `5.4677` (`2.21/2.16/1.09`) | `0.0504` | `0.0261` | `0.1057` | `0.0759` | `328.58` | `45c04be52969` |
| **Federated Round 3** | 3/3 clients / 150 imgs | `5.4166` (`2.22/2.14/1.06`) | `0.0527` | `0.0275` | `0.1226` | `0.0745` | `394.52` | `05e0dbb58e04` |
| **Federated Round 4** | 3/3 clients / 150 imgs | `5.2776` (`2.26/1.97/1.05`) | `0.0525` | `0.0272` | `0.1194` | `0.0736` | `447.52` | `38fbd5b2541f` |
| **Federated Round 5** | 3/3 clients / 150 imgs | `5.3745` (`2.19/2.11/1.08`) | `0.0525` | `0.0260` | `0.1576` | `0.0719` | `494.21` | `7366d880f0e6` |
| **Federated Round 6 (Final)** | 3/3 clients / 150 imgs | `5.0976` (`2.24/1.81/1.05`) | **`0.0561`** | **`0.0297`** | `0.2543` | `0.0731` | `530.12` | `6ab76210ac56` |

### Per-Class AP50 Progression

| Class | Initial (Round 0) | Federated Round 6 | Centralized (18 ep) |
| :--- | :--- | :--- | :--- |
| `pedestrian` | `0.0090` | **`0.0454`** (+5.0x) | `0.0725` |
| `people` | `0.0003` | **`0.0154`** (+45.1x) | `0.0472` |
| `bicycle` | `0.0000` | `0.0000` | `0.0064` |
| `car` | `0.2870` | **`0.3179`** | `0.4397` |
| `van` | `0.0007` | **`0.0085`** (+12.9x) | `0.0493` |
| `truck` | `0.0852` | `0.0824` | `0.0856` |
| `tricycle` | `0.0014` | **`0.0017`** | `0.0110` |
| `awning-tricycle` | `0.0006` | `0.0000` | `0.0074` |
| `bus` | `0.0994` | `0.0589` | `0.0938` |
| `motor` | `0.0001` | **`0.0311`** (+217.6x) | `0.0676` |

## 5. Diagnostic Findings & Failed Experiments (Recorded Honestly)

- **Trainable-only FedAvg (excluding BatchNorm running stats)** (`mAP50=0.0242` at 4 rounds x 2 ep on an earlier split) underperformed averaging all floating-point `state_dict` tensors (`mAP50=0.0277`) and dipped to `0.0023` in Round 3 because server-side BatchNorm `running_mean`/`running_var` drifted out of sync with averaged convolution weights.
- **Stateless `AdamW` across rounds (`lr0=0.002`, default `warmup_bias_lr=0.1`)** degraded below `SGD` (`mAP50=0.0158` after 4 rounds vs `0.0277` for `SGD` without `cls` head remapping) because resetting `AdamW` second moments each round caused `warmup_bias_lr=0.1` to overshoot biases.
- **Stateless `SGD` with default `warmup_epochs > 0` and `warmup_bias_lr=0.1`** caused a reproducible Round 2 validation collapse (`0.0224 -> 0.0112 -> 0.0031`) even on single-client round restarts; setting `warmup_epochs=0.0` and `warmup_bias_lr=learning_rate` eliminated the collapse (`0.0221 -> 0.0316 -> 0.0322 -> 0.0351` monotonically on single-client restarts).
- **Short 4-round x 2-epoch FL with `batch=8, lr=0.005`** (`56` optimizer steps/client vs Centralized's `152`) stopped mid-domain-adaptation dip (`mAP50=0.0445 < 0.0484` initial) because resetting SGD `momentum=0.937` every `14` steps roughly halves the effective step size relative to continuous centralized training. Increasing local steps/LR budget (`6` rounds x `3` epochs, `lr=0.008`, `batch=8`) lifted Federated `mAP50` past the initial baseline (`0.0484 -> 0.0561`) with bit-for-bit reproducibility across independent seeded runs.

## 6. Limitations & Production Caveats

- **Small VisDrone Subset & CPU Budget**: Results above were trained on `150` VisDrone images at `416x416` on CPU (`983.7s` federated total; `588.3s` centralized). Small-object rare classes (`bicycle`, `awning-tricycle`) remain near `0.0` under federated averaging at `416px` and `150` images; achieving production detection accuracy on full VisDrone requires full-dataset multi-GPU training at `>=640px` across more federated rounds.
- **Stateless Optimizer Horizon Gap**: Because standard FedAvg transmits model parameters without cross-round momentum state, federated training still trails centralized training (`mAP50=0.0561` vs `0.0880`) at matched epoch count (`18` epochs).
- **Artifact / Evidence File**: Machine-readable metrics are saved at `tests/output/yolo_fl_evidence.json` (excluded from git commits via `.gitignore`).
