# TrustFL Phase 2 YOLO Validation

> **Acceptance decision: COMPLETE.** The remediation and genuine VisDrone acceptance passed locally, including an independent sequence-disjoint test partition. All seven GitHub Actions jobs also passed on commit `424a459e3d843e3a9033adf56242abc27094638a`.

## Root causes and corrections

1. **COCO-to-VisDrone class transfer lacked explicit semantic adaptation.** The YOLO wrapper now preserves compatible backbone/neck state, transfers compatible detection-head hidden tensors, and copies output rows only for explicit class correspondences. The measured mappings are `pedestrian <- person`, `bicycle <- bicycle`, `car <- car`, `truck <- truck`, `bus <- bus`, and `motor <- motorcycle`. `people`, `van`, `tricycle`, and `awning-tricycle` remain unmapped; no COCO output mapping is claimed for them. The 10-class target model remains structurally unchanged.
2. **Dataset sample limits were not consistently applied.** Training and validation limits are now explicit, and evaluation processes the configured validation partition rather than falling back to an unintended small default. The real benchmark trains on each complete client partition. The partition CLI defaults to complete client training when a held-out test partition is requested.
3. **The previous evidence had no independent test partition.** The benchmark now assigns complete VisDrone source sequences to train, validation, and test before distributing training sequences among clients. It verifies pairwise image and sequence isolation, and checks that centralized training is exactly the union of client training data. Test evaluation occurs only after centralized training and all federated rounds.
4. **Federated flow and evidence needed explicit verification.** The existing focused regressions cover aggregation and delivery of the latest global parameters to subsequent client rounds, including parameter structure/type compatibility. The benchmark records per-round successful-client/sample counts, parameter hashes and deltas, split/source hashes, checkpoint provenance, environment, dependencies, seeds, and full training configurations.

## Genuine VisDrone acceptance

Command executed:

```bash
TRUSTFL_RUN_REAL_VISDRONE=1 .venv/bin/pytest tests/integration/distributed/test_visdrone_acceptance.py -v -s
```

**Result:** `1 passed in 2125.14s (0:35:25)`. This ran against 548 genuine local VisDrone image/annotation pairs and the cached COCO-pretrained `yolov8n.pt`; the generated evidence records `is_simulated: false`. All three tested models evaluated the same independent 83-image test partition after training, and the acceptance assertions verified its hash, complete evaluation count, and exclusion from training/model selection.

The deterministic sequence-group split assigned 31 source sequences / 382 images to training, 22 / 83 to validation, and 23 / 83 to test. Every split contains all 10 classes. The 382 training images were assigned to clients as 128, 129, and 125 images; centralized training used that exact union. No image or source sequence overlaps between train, validation, and test or between clients.

### Results on the shared held-out validation partition

| Model / stage | mAP50 | mAP50-95 | Precision | Recall |
|---|---:|---:|---:|---:|
| Initial pretrained | 0.035609 | 0.022059 | 0.058512 | 0.113488 |
| Centralized | 0.112935 | 0.055097 | 0.312295 | 0.160822 |
| Federated round 1 | 0.018362 | 0.007247 | 0.039214 | 0.063226 |
| Federated round 2 | 0.066072 | 0.030973 | 0.338102 | 0.100472 |
| Federated round 3 | 0.065824 | 0.032070 | 0.391687 | 0.084912 |
| Federated round 4 | 0.079738 | 0.040738 | 0.299364 | 0.099097 |
| Federated round 5 | 0.073594 | 0.038066 | 0.179432 | 0.100427 |
| Federated round 6 | 0.078438 | 0.038641 | 0.173381 | 0.103905 |

### Results on the independent held-out test partition

| Model | mAP50 | mAP50-95 | Precision | Recall |
|---|---:|---:|---:|---:|
| Initial pretrained | 0.032693 | 0.018705 | 0.064477 | 0.120750 |
| Centralized | 0.112489 | 0.059894 | 0.381590 | 0.151406 |
| Federated final | 0.073105 | 0.040279 | 0.188014 | 0.096662 |

Per-class test AP values:

| Class | Initial AP50 | Central AP50 | Federated AP50 | Initial AP50-95 | Central AP50-95 | Federated AP50-95 |
|---|---:|---:|---:|---:|---:|---:|
| pedestrian | 0.044946 | 0.106386 | 0.059548 | 0.019721 | 0.034603 | 0.021110 |
| people | 0.000003 | 0.081704 | 0.037449 | 0.000001 | 0.020526 | 0.012815 |
| bicycle | 0.000521 | 0.004890 | 0.002179 | 0.000156 | 0.001113 | 0.000776 |
| car | 0.233106 | 0.487787 | 0.381073 | 0.135798 | 0.280082 | 0.204524 |
| van | 0.010414 | 0.070788 | 0.038446 | 0.005145 | 0.038910 | 0.020678 |
| truck | 0.017176 | 0.043517 | 0.045051 | 0.012231 | 0.028740 | 0.029113 |
| tricycle | 0.000220 | 0.046943 | 0.011146 | 0.000125 | 0.021128 | 0.003985 |
| awning-tricycle | 0.000000 | 0.011702 | 0.002137 | 0.000000 | 0.005690 | 0.001036 |
| bus | 0.014670 | 0.178283 | 0.115043 | 0.012103 | 0.140765 | 0.100662 |
| motor | 0.005871 | 0.092887 | 0.038978 | 0.001772 | 0.027385 | 0.008089 |

The federated model improved over the initial model on both held-out partitions but did not match the centralized baseline. Every federated round completed with 3/3 successful clients and 382 examples processed. Final parameter deltas from initialization were L1 `1089.663128` and L2 `5.583796`; the initial and final global parameter hashes differ.

## Reproducible evidence and provenance

Machine-readable evidence is retained in [`phase12-yolo-validation-evidence.json`](./phase12-yolo-validation-evidence.json). It contains full-precision aggregate/per-class metrics, all round results, source and split SHA-256 hashes, class distributions, the sequence manifest, dependency versions, hardware, seeds, and complete centralized/client training configurations.

- **Dataset:** 548 valid image/annotation pairs; 38,759 boxes. Source image SHA-256: `1c0bb76b89ce5edd3148a3d2a5e15b7e02a7e2b4a2cd53f19ead8eb4e629ee9a`; source annotation SHA-256: `d14a060d93f0c4825e131cf849e53ab8e26fc885a9f1628b0e3ae8ec29a617a1`.
- **Manifest SHA-256:** `e98cb9bc307815a0b34cd508b68354fc735892a2e9de2547cbd7e1bfebc70be4`.
- **Split hashes:** validation `56790f0395ef8116b2274dddbd3a0b4522c7b5e5d2f56bdf6b9cd8e2bddca2e5`; test `3285b59471483dbe467f6e5a010a93eb5a43539d2825b02ade531317c7fe7b54`.
- **Checkpoint:** `yolov8n.pt`, SHA-256 `f59b3d833e2ff32e194b5bb8e08d211dc7c5bdf144b90d2c8412c47ccfc83b36`. Transfer record: 313 compatible tensors, 36 detection-head hidden tensors, 36 output tensors for mapped classes, and 6 explicit class mappings.
- **Hardware/software:** Linux x86_64, 12 logical CPUs, CPU-only; Python 3.11.16, PyTorch 2.15.0+cpu, torchvision 0.29.2+cpu, Ultralytics 8.4.219, NumPy 2.4.6, Pillow 13.0.0, OpenCV 5.1.0.95.
- **Federated configuration:** 6 rounds, 3 local epochs per client per round, batch size 8, image size 416, SGD learning rate 0.008, `lrf=1.0`, warmup 0, seed 42, client seeds 42/43/44, CPU, AMP off. Centralized training used 18 epochs on the identical 382-image training union; the JSON includes its full configuration.
- **Evaluation:** confidence threshold 0.001, IoU threshold 0.6. Full per-class AP50 and AP50-95 values for initial, centralized, and final federated models are present for both validation and test.

No dataset or checkpoint was committed.

## Validation and CI

- Genuine acceptance command above — **passed**, 1 test.
- `PYTHONPATH=packages/ml_core .venv/bin/pytest tests/unit/ml/test_partition_preparation.py -q` — **passed**, 4 tests.
- `.venv/bin/ruff check datasets/tools/visdrone_prep/prepare.py scripts/run_yolo_fl.py tests/unit/ml/test_partition_preparation.py tests/integration/distributed/test_visdrone_acceptance.py` — **passed**.
- `.venv/bin/python -m py_compile datasets/tools/visdrone_prep/prepare.py scripts/run_yolo_fl.py tests/unit/ml/test_partition_preparation.py tests/unit/ml/test_yolo_phase2.py tests/integration/distributed/test_visdrone_acceptance.py` — **passed**.
- `.venv/bin/pytest -q` — **passed**, 315 tests collected (314 passed, 1 skipped); the opt-in genuine VisDrone test was skipped in this generic run and passed separately above.
- GitHub Actions run [47833177658](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/47833177658) completed successfully on `main` at commit `424a459e3d843e3a9033adf56242abc27094638a`. All seven jobs passed: `python-tests` (314 passed, 1 opt-in VisDrone test skipped), `contract-tests`, `supply-chain`, `frontend-tests`, `zk-tests`, `docker-build`, and `compose-e2e`.

## Limitations and completion decision

- Real-data acceptance, independent test evaluation, explicit class transfer, sample-limit checks, and reproducible benchmark evidence have been verified.
- The federated result trails the centralized baseline, and rare-category AP remains low; this run establishes observed behavior, not production detector quality.
- **Phase 2 is COMPLETE.** The independent held-out test results, local full suite, genuine VisDrone acceptance, and all seven CI jobs satisfy the Phase 2 gates. Phase 3 acceptance is tracked separately in [`phase13-production-acceptance-report.md`](./phase13-production-acceptance-report.md).
