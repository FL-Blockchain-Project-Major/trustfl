# TrustFL Phase 2 YOLO Validation

> **Acceptance decision: INCOMPLETE.** The class adaptation and evaluation-limit regressions are fixed, the genuine VisDrone acceptance command passed, and local Python tests and lint passed. Phase 2 is not marked complete because no post-change GitHub Actions run (including Compose E2E) could be obtained, and the benchmark has no independent test partition.

## Findings and corrections

1. **COCO class outputs were not explicitly adapted.** Shape-compatible checkpoint loading did not establish semantic correspondence between COCO and VisDrone classes. `YOLODetector` now transfers compatible backbone/neck state, copies compatible class-head hidden channels into the standard VisDrone `nc=10` head, and copies output rows only for explicit class mappings. The measured mappings are `pedestrian <- person`, `bicycle <- bicycle`, `car <- car`, `truck <- truck`, `bus <- bus`, and `motor <- motorcycle`. `people`, `van`, `tricycle`, and `awning-tricycle` remain unmapped; no COCO output rows are claimed for them.
2. **Evaluation limits were inconsistent.** The client did not consistently pass the configured validation limit, wrapper evaluation had a 15-image default, training had a separate 20-image cap, and the standalone client path added a 10-image evaluation cap. Training and validation limits are now explicit and consistently passed; omitted limits no longer silently truncate a dataset.
3. **Federated parameter flow needed regression coverage.** Tests now verify sample-weighted aggregation and that clients receive the current global parameters on the next round. YOLO parameter serialization records ordered floating-point state entries, validates layer count and flattened shape, rejects non-finite updates, restores original tensor dtypes, and strictly loads the resulting state.
4. **Benchmark evidence was incomplete/stale.** The acceptance run now writes machine-readable evidence to [`phase12-yolo-validation-evidence.json`](./phase12-yolo-validation-evidence.json), including source and split hashes, model/checkpoint provenance, environment and dependency versions, seeds, training configs, per-class metrics, round results, and parameter deltas.

## Genuine VisDrone acceptance

**Command executed**

```bash
TRUSTFL_RUN_REAL_VISDRONE=1 .venv/bin/pytest tests/integration/distributed/test_visdrone_acceptance.py -v -s
```

**Result:** `1 passed in 1242.68s (0:20:42)`. This was the opt-in acceptance test against the local VisDrone dataset and cached COCO checkpoint; the emitted evidence records `is_simulated: false`. The test asserts the real-data marker, disjoint training/validation partitions, expected checkpoint SHA-256, class mappings, a positive parameter change, and improved mAP50 over the initial model.

The evaluation used the same `global_val` split for pretrained, centralized, and federated models: 50 images and 3,796 boxes. The client-training partitions were disjoint, and the centralized partition was checked as the exact union of those client partitions. The benchmark manifest records a SHA-256 for the manifest, raw image and annotation sources, and every split. The held-out split hash is `4cc4cc5faad24afd02e6d9326cc60e13c4d93afb8e8a44f855fed64fe379b302`.

### Results

All three comparisons use that same validation split. Values below are rounded to four decimal places from the machine-readable output; the JSON retains full precision.

| Model / stage | Training data | mAP50 | mAP50-95 | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| Initial COCO-pretrained, adapted | — | 0.0322 | 0.0182 | 0.0602 | 0.1243 |
| Centralized | 150 images, 18 epochs | 0.0840 | 0.0439 | 0.2507 | 0.1201 |
| Federated round 1 | 3 clients, 150 images | 0.0302 | 0.0142 | 0.8223 | 0.0384 |
| Federated round 2 | 3 clients, 150 images | 0.0418 | 0.0224 | 0.4819 | 0.0493 |
| Federated round 3 | 3 clients, 150 images | 0.0477 | 0.0253 | 0.2880 | 0.0598 |
| Federated round 4 | 3 clients, 150 images | 0.0485 | 0.0254 | 0.3149 | 0.0642 |
| Federated round 5 | 3 clients, 150 images | 0.0522 | 0.0275 | 0.1960 | 0.0722 |
| Federated round 6 | 3 clients, 150 images | 0.0515 | 0.0263 | 0.1897 | 0.0719 |

| Class | Initial AP50 | Central AP50 | Federated AP50 | Initial AP50-95 | Central AP50-95 | Federated AP50-95 |
|---|---:|---:|---:|---:|---:|---:|
| pedestrian | 0.0546 | 0.0725 | 0.0504 | 0.0239 | 0.0247 | 0.0185 |
| people | 0.0000 | 0.0433 | 0.0160 | 0.0000 | 0.0119 | 0.0037 |
| bicycle | 0.0000 | 0.0039 | 0.0000 | 0.0000 | 0.0007 | 0.0000 |
| car | 0.2028 | 0.4437 | 0.3028 | 0.1157 | 0.2292 | 0.1390 |
| van | 0.0135 | 0.0352 | 0.0143 | 0.0076 | 0.0160 | 0.0064 |
| truck | 0.0374 | 0.0703 | 0.0633 | 0.0268 | 0.0503 | 0.0527 |
| tricycle | 0.0003 | 0.0153 | 0.0019 | 0.0002 | 0.0103 | 0.0006 |
| awning-tricycle | 0.0000 | 0.0099 | 0.0000 | 0.0000 | 0.0079 | 0.0000 |
| bus | 0.0096 | 0.0676 | 0.0396 | 0.0059 | 0.0618 | 0.0356 |
| motor | 0.0034 | 0.0787 | 0.0264 | 0.0023 | 0.0263 | 0.0060 |

The final federated model improved mAP50 over the initial model (`0.0322 -> 0.0515`) but did not match the centralized baseline (`0.0840`). All six rounds had 3/3 successful clients and 150 samples processed. The final parameter deltas from initialization were L1 `522.778893` and L2 `4.194007`; the global model SHA-256 changed from `1845256257415776d351b8ae0e6b9d4ae1f0e3dc7e1939bdbd9ae04fbc7e8eeb` to `200f9ac2740fa89a9b999fd7a31f0459889cf5a362d4aee5aebc041476a60939`.

### Provenance and configuration

- **Dataset:** VisDrone, with train/validation disjointness verified. Training is 3 clients × 50 images; centralized training is the exact 150-image client union; held-out validation is 50 images. No test partition was present or used.
- **Dataset manifest SHA-256:** `a70babdf87b4d086762b00ddbdb309365fc2ae8c8fc46be53d34c2232292169a`.
- **Pretrained checkpoint:** COCO `yolov8n.pt`, SHA-256 `f59b3d833e2ff32e194b5bb8e08d211dc7c5bdf144b90d2c8412c47ccfc83b36`.
- **Transfer record:** 313 compatible state tensors, 36 class-head hidden tensors, 36 class-head output tensors, and 6 mapped VisDrone classes. The target model uses the standard `nc=10` architecture.
- **Hardware:** Linux x86_64, 12 logical CPUs, 12th Gen Intel Core i7-1255U; CPU-only (`cuda_available: false`).
- **Software:** Python 3.11.16, PyTorch 2.15.0+cpu, torchvision 0.29.2+cpu, Ultralytics 8.4.219, NumPy 2.4.6, Pillow 13.0.0, OpenCV 5.1.0.95.
- **Federated configuration:** 6 rounds, 3 local epochs per client per round, image size 416, batch size 8, SGD (`lr=0.008`, `momentum=0.937`, `weight_decay=0.0005`), `lrf=1.0`, warmup 0, warmup bias LR 0.008, CPU, AMP off. Dataset/global/central seeds are 42; client seeds are 42, 43, and 44.
- **Centralized configuration:** 18 epochs over the same 150 images, with the same model, image size, batch size, SGD settings, and validation; `lrf=0.1`, warmup 1 epoch, seed 42.
- **Validation:** `conf_threshold=0.001`, `iou_threshold=0.6`; the JSON includes full per-class AP50 and AP50-95 for initial, centralized, and every federated round.

The evidence JSON contains complete per-client/central training configuration objects, package versions, hashes for all recorded data splits, per-round client/sample counts and metrics, per-round model hashes and parameter deltas, and initial/final model hashes. It is intentionally limited to hashes and metadata; no dataset or checkpoint is committed.

## Validation and CI

- `.venv/bin/pytest -q` — passed; the opt-in VisDrone acceptance test was skipped in this generic run and passed separately with the command above.
- `.venv/bin/ruff check .` — passed.
- `git diff --check` — passed.
- The full Python run includes the YOLO, aggregation, ZKP, blockchain, lifecycle, and integration tests.
- Latest available GitHub Actions run: [run 47768836794](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/47768836794). Its seven jobs (`python-tests`, `zk-tests`, `contract-tests`, `frontend-tests`, `supply-chain`, `docker-build`, `compose-e2e`) all succeeded, but that run predates these changes and is **not** evidence for the current worktree.
- No post-change GitHub Actions run is available: the worktree changes have not been pushed and `gh` is unauthenticated. Local Compose E2E was not run; the CI workflow requires Cargo, which is not installed here, and this checkout already has a `.env` file that was deliberately left untouched.

## Limitations and completion decision

- There is no independent test partition in the benchmark; only training and held-out validation separation is established. No test-set metrics are claimed.
- The subset and CPU budget produce weak per-class performance for rare classes, and the federated result trails centralized training. These metrics establish that training and aggregation changed the global model, not production detector quality.
- **Phase 2 remains INCOMPLETE** until a post-change CI run confirms all seven jobs (including Compose E2E), and the data/evaluation plan provides an independent test partition or explicitly scopes acceptance to train/validation only. No Phase 3 work was started.
