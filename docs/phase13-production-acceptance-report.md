# TrustFL — Phase 13 Production Security & Distributed Deployment Acceptance Report

**Date**: 2026-11-27  
**Target**: Production Security Hardening, Multi-Process TLS + ZKP + Real YOLO Federated Lifecycle, and Recovery Validation

## Phase 3B.1 CI Regression Remediation — 2026-12-08

- **Superseded failing runs**:
  - Commit `d156ae9a36cde3ed8c87390936568e932159fb02` failed in GitHub Actions run [48097255733](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/48097255733) due to PostgreSQL migration `DATABASE_URL` scoping, Kustomize/Helm/kubeconform checksum paths, and Compose E2E `wait_for_coordinator`/`check_lifecycle` syntax.
  - Commit `00a2512546a53cc78021ab8f5b260c9c14a3ddae` passed 7/8 jobs in GitHub Actions run [48101376256](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/48101376256) (`python-tests`: 359 passed, 1 skipped), with `compose-e2e` failing only on `read_tx_code` missing `-o /dev/null` in `.github/workflows/ci.yml`.
- **Scope distinction**:
  - **Single-host acceptance**: Local unit, integration, contract, ZKP, frontend, supply-chain, and manifest checks.
  - **Multi-process/container acceptance**: Single-host multi-process TLS/ZKP/YOLO and local Compose E2E lifecycle (3 clients, 3 rounds, ZKP, IPFS, Hardhat, Dashboard).
  - **Independent-host WAN acceptance**: **NOT EXECUTED** (no separately hosted machines or routed WAN environment provisioned).
  - **Phase 14 HA/DR acceptance**: **NOT ACCEPTED** until real infrastructure failover and recovery drills pass.
- **Remaining governance & readiness blockers**:
  - `main` branch protection and required status checks not yet configured.
  - Review/merge policy not yet established.
  - Signed release and immutable image provenance not yet established.

## Phase 3 Transition Update — 2026-12-07

Phase 2 is complete. GitHub Actions run [47833177658](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/47833177658) completed successfully on `main` at `424a459e3d843e3a9033adf56242abc27094638a`; all seven jobs passed (`python-tests`, `contract-tests`, `supply-chain`, `frontend-tests`, `zk-tests`, `docker-build`, and `compose-e2e`). The Python job reported 314 passed and one opt-in VisDrone acceptance test skipped; genuine VisDrone acceptance passed separately as documented in the Phase 2 report.

The local Phase 13 acceptance and distributed lifecycle tests also passed:

```bash
.venv/bin/pytest tests/integration/distributed/test_phase13_production_acceptance.py tests/integration/distributed/test_distributed_fl.py -v
```

Result: **13 passed in 242.16s**. These tests establish single-host process, TLS/ZKP, and distributed lifecycle behavior; they do not establish physical multi-machine WAN behavior.

### Phase 3 readiness and outstanding external requirements

- **Selected scope for this continuation: local-only deployment validation.** Local production/development Compose configuration validation and the process/TLS/ZKP distributed acceptance tests passed. The Compose end-to-end stack passed in the GitHub Actions runner; it was not launched against this workstation's services.
- **Real multi-machine WAN acceptance remains NOT EXECUTED.** The current environment has Docker and `ip`, but no configured cloud CLI (`az`, `aws`, `gcloud`), Terraform/OpenTofu, `kubectl`, or cloud credential environment variables; no active network namespaces were present. This is an environment probe, not proof that a particular provider account or external host does not exist.
- The user selected local-only validation; no real WAN target is provisioned for this continuation. Tier 3 results must remain unclaimed unless the scope changes and independent edge/control-plane hosts and supporting services are provided.
- `docker compose -f docker-compose.yml config --quiet` passed. `docker compose -f docker-compose.published.yml config --quiet` also passed with disposable CI-style placeholder values; neither command printed resolved configuration or secrets.
- The root `LICENSE` file is tracked in this checkout. GitHub branch-protection settings could not be verified because the local GitHub CLI is unauthenticated.
- The supply-chain job passed, including repository/Helm Trivy scans and the Gitleaks history scan. The tracked ZKP `.wasm`/`.zkey` runtime artifacts are explicitly allowlisted in `.gitignore`; no model checkpoint files were found in the tracked-suffix check.

## Phase 3B Portability Remediation — Earlier Baseline

This section records the earlier Phase 3B baseline. Its “current worktree”
validation snapshot was superseded by the Phase 3B.1 identity-isolation
changes documented below.

The current worktree adds provider-neutral Compose lifecycle and endpoint
preflight commands in `scripts/deploy.py`, externalizes Compose host binds and
dependency URLs, makes API readiness fail with HTTP 503 when required checks
are unavailable, and installs the Node ZKP verification runtime in the API
image. Readiness reports component states without printing dependency URLs or
credentials. The deployment guide now distinguishes single-host, multi-process,
and independently hosted acceptance.

### Local verification

- `.venv/bin/pytest tests/ -v --tb=short`: **326 passed, 1 skipped in 329.24s**.
  The opt-in real VisDrone test was skipped because this run did not set
  `TRUSTFL_RUN_REAL_VISDRONE=1` with `datasets/raw/visdrone` present. The
  distributed Phase 13 process/TLS/ZKP acceptance tests were included and
  passed in this run.
- Targeted deployment/readiness tests passed:
  `.venv/bin/pytest tests/api/test_published_compose.py tests/unit/test_deployment_automation.py -q`.
- `.venv/bin/ruff check .`, `scripts/validate_deployment.py`, and
  `scripts/validate_supply_chain.py` passed.
- Both development and published Compose profiles passed
  `scripts/deploy.py validate`; the published profile used disposable
  CI-style placeholders and the resolved configuration was not printed.
- API image build was attempted with
  `docker build -t trustfl-api-phase3b -f apps/api/Dockerfile .`, but stopped
  before completion. The host had **1.7 GB free disk** (reported as 100% used);
  the build reached installation of the repository's existing CUDA-enabled
  PyTorch requirements, including a 539.1 MB Torch wheel and 519.2 MB cuDNN
  wheel. The API image and its invalid-proof container smoke test therefore
  remain **unverified**. No shared Docker images, caches, or volumes were
  pruned.
- No GitHub Actions run was started for this worktree. Run `47833177658` is
  evidence for its recorded commit, not for these Phase 3B changes. The
  Compose end-to-end lifecycle was not rerun against the current worktree.

### Phase 3B acceptance matrix

| Deployment tier | Current evidence | Status |
|---|---|---|
| Compose configuration portability | Development and published profiles validated; regression tests cover endpoint/port overrides | **PASS — configuration only** |
| Separate local processes | Distributed Phase 13 process/TLS/ZKP tests passed in the full Python suite | **PASS — single host** |
| API container and Compose lifecycle | API image build did not finish under available disk capacity; Compose E2E not rerun for this worktree | **NOT VERIFIED** |
| Independent-host WAN | No separately hosted machines or routed WAN acceptance run was available | **NOT EXECUTED** |

**Phase 3B acceptance was INCOMPLETE at that baseline.** Local tests establish
the process path and configuration checks, but they do not prove the API
container build, Compose E2E lifecycle, or independent-host WAN operation.

---

## Phase 3B.1 — Deployment Portability and Identity Isolation — 2026-12-07

This section supersedes the earlier baseline for the current uncommitted
worktree.

### Root causes addressed

- Production clients previously could reach identity loading without an
  explicit identity-store mode. Production startup now requires a stable client
  ID, an explicit file or environment key store, HTTPS for remote coordinators,
  and the required ZKP artifacts.
- Local Compose provisioning previously coupled client private keys and public
  enrollment data. Provisioning now writes the public allowlist separately and
  gives each client its own private-key volume; the configured client count
  determines which identities are created.
- Published Compose previously bundled local infrastructure and enrollment
  compatibility settings. It now runs only the API, coordinator, and dashboard
  against external services, with production coordinator checks enabled.
- Kubernetes ConfigMaps cannot hold the repository's ZKP WASM artifact because
  it exceeds the 1 MiB ConfigMap limit. Kubernetes and Helm now expect a
  pre-provisioned, read-only ZKP-artifact PVC. Image references were aligned
  with the release registry namespace.
- API enrollment retries for the same client ID, federation, and public key
  are idempotent; substituting another identity for an existing ID conflicts.

The integration suite initially exposed a missing `FL_KEY_STORE=file` setting
in its production client-process fixture. The fixture was corrected, and the
affected real multi-process TLS/ZKP/YOLO test passed on rerun.

### Current-worktree validation

- `.venv/bin/pytest -q -rA`: **343 passed, 1 skipped** (exit code 0). The
  skipped test is the opt-in genuine VisDrone acceptance test; this run did not
  set `TRUSTFL_RUN_REAL_VISDRONE=1` with `datasets/raw/visdrone` present.
- `.venv/bin/pytest tests/integration/distributed/test_phase13_production_acceptance.py::TestPhase13ProductionAcceptance::test_multiprocess_tls_zkp_yolo_full_lifecycle -v -s`:
  **1 passed in 115.71s**.
- Focused deployment/API/Compose regression tests: **25 passed**.
- Ruff, deployment-configuration validation, supply-chain validation, both
  Compose configuration checks, workflow YAML parsing, shell syntax checks,
  and `git diff --check` passed.
- `scripts/render_k8s.py` could not render the production overlay:
  **Kustomize and kubectl are not installed**. Helm is also unavailable, so
  neither Kustomize nor Helm rendering was verified.
- No container image build or Compose E2E lifecycle was run for this worktree.
  At validation time the filesystem had only 2.1 GB free (99% used), so
  heavyweight image builds were avoided.
- No GitHub Actions run was started for these local changes. Run
  [47833177658](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/47833177658)
  remains evidence for the earlier Phase 2 commit only; it is not CI evidence
  for this worktree.
- Independent-host WAN acceptance was not executed.

### Phase 3B.1 acceptance matrix

| Gate | Evidence | Status |
|---|---|---|
| Client identity isolation and enrollment behavior | Focused tests and complete Python suite passed | **PASS — local tests** |
| Development and published Compose configuration | Both Compose configurations validated | **PASS — configuration only** |
| Full Python tests | 343 passed; opt-in VisDrone acceptance skipped | **PASS — with stated skip** |
| Kubernetes/Helm render | Required rendering tools unavailable | **NOT VERIFIED** |
| Container builds and Compose E2E | Not run under current disk constraints | **NOT VERIFIED** |
| Current-worktree GitHub Actions | No run started | **NOT VERIFIED** |
| Independent-host WAN | No separately hosted acceptance run | **NOT EXECUTED** |

**Phase 3B.1 acceptance remains INCOMPLETE.** Local configuration and Python
tests do not establish rendered Kubernetes/Helm resources, container-build or
Compose E2E behavior, current CI status, or WAN operation. Do not advance to
Phase 4 or report those gates as passed.

## 1. Deployment Topology Distinction

To avoid overstating single-host validation as multi-machine production validation, TrustFL explicitly separates three deployment tiers:

| Tier | Description | What It Validates | Executed Here |
|---|---|---|---|
| **Tier 1: Multi-Process Loopback + TLS** | Separate OS processes (`apps/client/main.py`, `CoordinatorServer`, TLS proxy) on one host with isolated working dirs, isolated datasets, and unique Ed25519 keys | Real YOLO training, Groth16 ZKP verification, TLS CA validation, allow-list enrollment, FedAvg, artifact SHA-256, recovery | **Yes** (`test_phase13_production_acceptance.py`) |
| **Tier 2: Linux Netns NAT Emulation** | Single-host Linux network namespaces with per-site NAT (`MASQUERADE`) and NGINX 80/443 forwarding | Outbound-only edge NAT traversal, NGINX rate limiting & TLS termination | Documented in `docs/SCENARIO_3_WALKTHROUGH.md` |
| **Tier 3: Multi-Machine WAN Production** | Independent physical/cloud VMs across real internet links with PostgreSQL, Kubo IPFS, and live EVM RPC | Real WAN latency, DNS, Let's Encrypt, external KMS, multi-host failure modes | **Not executed** (requires external hosts) |

---

## 2. Stage 1 Remediation Summary

1. **Real YOLO Enforcement (`apps/client/main.py`)**:
   - Removed silent fallback to `synthetic_train_fn` when dataset directories are missing.
   - Added `--allow-synthetic` / `FL_ALLOW_SYNTHETIC_TRAINING` gated strictly to non-production (`ENVIRONMENT != production`).
   - Production fails closed at startup if dataset, annotations, model weights, or Ultralytics runtime are missing or invalid.
2. **Dashboard Authentication (`apps/dashboard/libs/auth.ts`, `route.ts`, `session/route.ts`)**:
   - Removed `Sec-Fetch-Site` and `Referer` authentication bypasses.
   - Implemented constant-time Bearer token verification and `HttpOnly; SameSite=Strict` HMAC-SHA256 session cookies without exposing `API_READ_KEY` or `DASHBOARD_ACCESS_KEY` to browser bundles.
3. **Production ZKP Readiness (`docker-compose.published.yml`, `apps/api/api/routers/health.py`)**:
   - Added `ZKP_ARTIFACTS_DIR=/zkp-artifacts` and read-only `${ZKP_ARTIFACTS_DIR}:/zkp-artifacts:ro` volume mount to the `api` service (matching `coordinator`).
   - Updated `api` healthcheck to verify `/health/ready` reports `"ready"` and hardened `_zkp_ready()` against unset `ZKP_ARTIFACTS_DIR`.
4. **Documentation (`docs/SCENARIO_3_WALKTHROUGH.md`)**:
   - Removed outdated claims that YOLO training is simulated.

---

## 3. Infrastructure Requirements & Deployment Steps

### Cloud / Control-Plane Host
- **Runtime**: Linux, Python 3.11/3.12, Node.js 22/24 (ZKP verifier & Next.js dashboard), Docker Compose v2 (optional).
- **Required Services**: PostgreSQL 15+ (UTF-8), Redis 7.4+, IPFS Kubo v0.32.1, EVM JSON-RPC endpoint, NGINX TLS reverse proxy.
- **Required Environment Variables (Production)**:
  - `ENVIRONMENT=production`
  - `API_AUTH_REQUIRED=true`, `API_READ_KEY`, `API_WRITE_KEY`, `API_ADMIN_KEY`, `DASHBOARD_ACCESS_KEY`
  - `COORDINATOR_REQUIRE_SIGNATURES=true`, `COORDINATOR_REQUIRE_ZKP=true`
  - `ZKP_ARTIFACTS_DIR=/zkp-artifacts`, `ZKP_VERIFY_COMMAND=node /app/packages/zkp/src/verify-cli.js`
  - `COORDINATOR_ENROLLMENT_ALLOWLIST` or `COORDINATOR_ENROLLMENT_ALLOWLIST_FILE`
  - `COORDINATOR_MAX_BODY_BYTES=134217728` (128 MB for real YOLOv8n state dicts)

### Edge Client Sites
- Outbound HTTPS (443) only; no inbound ports required.
- Dedicated local Ed25519 keypair (`FL_IDENTITY_PATH`) and private local VisDrone dataset (`FL_DATASET_DIR`).
- Trusted CA bundle (`FL_CA_BUNDLE`) when using a private PKI.

---

## 4. Recovery & Failure Handling

- **Coordinator Restart Mid-Round**: `CoordinatorPersistence` stores `current_round`, `registered_clients`, `pending_updates`, `verifier` (`accepted_model_versions`, `used_nonces`), and `global_artifact` (`uri`, `sha256_hash`, `model_version`). On restart, `CoordinatorState` reloads the global artifact and verifies both SHA-256 and `hash_parameters(global_parameters) == model_version` before accepting further updates.
- **Tampered Artifacts**: Any mismatch between persisted SHA-256 or model version raises `ValueError` in `load_artifact`; `CoordinatorState` catches the error, logs it, and resets `global_parameters` to empty rather than loading the tampered weights.
- **Duplicate / Replay Updates**: Rejected via `(client_id, round_id)` reservation and persisted `used_nonces`.
- **Failed / Dropped Clients**: `round_timeout_seconds` finalizes/advances timed-out rounds cleanly without deadlocking healthy clients.

---

## 5. Measured Acceptance Results

Verified via `tests/integration/distributed/test_phase13_production_acceptance.py`:
- **Multi-Process TLS + Groth16 ZKP + Real YOLOv8n (2 client processes × 2 rounds)**:
  - Untrusted HTTPS without CA bundle: rejected (`SSLError`).
  - Trusted HTTPS with CA bundle: `200 OK`, both client OS processes exited `0`.
  - Both rounds finalized with `num_successful_clients == 2`, `map50` reported, `accuracy_proxy` absent.
  - Blockchain lifecycle recorded: `2 × register_client`, `2 × create_round`, `2 × activate_round`, `4 × submit_update`, `4 × mark_verification_state`, `4 × record_aggregation`, `2 × finalize_round`.
- **Security Controls**: Un-allowlisted client rejected (`401`/`403`), missing ZKP rejected (`400`/`401`/`403`), duplicate submission rejected.
- **Recovery & Timeout**: Restart recovery restored round/pending/nonce state; tampered artifact rejected (`global_parameters` reset to empty); dropped client triggered clean round timeout.
- **External IPFS + Hardhat Stack**: The standard integration suite provisions isolated `ipfs daemon` and `hardhat node`, deploys `ClientRegistry`, `TrainingRoundRegistry`, and `UpdateRegistry`, verifies `IPFSStorageClient` `ipfs://` save/load + SHA-256 integrity, and verifies 7 `CONFIRMED` on-chain transactions via `BlockchainClient`.

---

## 6. Known Limitations & Remaining Production Blockers

1. **External Infrastructure Required for Integration CI**: Live `ipfs daemon` and `hardhat node` are exercised by the standard integration suite. CI runners must provide the Kubo CLI and Node.js/Hardhat dependencies; their absence is a test failure, not a skip.
2. **Multi-Machine WAN Testing**: Physical multi-host deployment across distinct cloud/edge VMs was **not executed** on this single-host environment and remains an operational verification step on target infrastructure.
3. **YOLOv8n Payload Size Through Reverse Proxies**: Resolved in NGINX configs (`docs/DEPLOYMENT_SCENARIOS.md`, `docs/SCENARIO_3_WALKTHROUGH.md`) by keeping `client_max_body_size 1M;` as the server default and allowing `client_max_body_size 128M;` specifically on `location = /submit` to match `COORDINATOR_MAX_BODY_BYTES=134217728`, and updated Kubernetes/Helm ingress manifests (`deploy/k8s/base/ingress.yaml`, `deploy/helm/trustfl/templates/ingress.yaml`) to `proxy-body-size: "128m"`.

## Phase 3B.1 Remediation Recheck — 2026-12-08

This recheck supersedes the earlier Phase 3B.1 validation matrix above where
results differ. The worktree is on `main`, based on
`301b89c5a5c8dc5cc1c848b6b04f2753142e3ca7`; the remediation changes are
uncommitted, so there is no remediation commit SHA.

### Changes and local verification

- GHCR image references now use
  `ghcr.io/fl-blockchain-project-major/trustfl`. Deployment validation checks
  image references against the publish workflow.
- CI now defines pinned Kustomize, Helm, and kubeconform validation for the
  production overlay and Helm chart, with fixture values and no real secrets.
- Compose provisioning enforces the four-client topology limit and persistent
  private-key storage; unsupported or inactive identities fail closed.
- API client lifecycle mutations and coordinator authorization now synchronize
  against the authoritative database record. Stale credentials fail closed,
  key rotation requires re-enrollment, and coordinator update handling keeps
  authorization locked through durable side effects.
- `.venv/bin/pytest tests/ -q -rA --tb=short`: **355 passed, 1 skipped**.
  The skipped test is the opt-in VisDrone acceptance test; it was not run with
  real VisDrone data in this recheck.
- JavaScript suites: dashboard **12 passed**, ZKP **8 passed**, Solidity
  contracts **23 passed**.
- `.venv/bin/ruff check .`, `scripts/validate_deployment.py`, and
  `scripts/validate_supply_chain.py` passed.
- Kustomize 5.6.0 and Helm 3.16.4 rendered successfully. Helm lint passed.
  kubeconform 0.6.7 validated **33 resources: 33 valid, 0 invalid, 0 errors**
  against Kubernetes 1.31 schemas. Custom rendered-resource checks passed for
  both Kustomize and Helm output.
- API, coordinator, client, and dashboard images were built locally. The
  client image build succeeded on retry after a transient PyPI timeout.

### CI and Compose evidence

The latest available Actions run is
[47888274652](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/47888274652),
on commit `301b89c5a5c8dc5cc1c848b6b04f2753142e3ca7`, not on this uncommitted
worktree. Its seven existing jobs all succeeded: `python-tests`,
`frontend-tests`, `contract-tests`, `zk-tests`, `supply-chain`, `docker-build`,
and `compose-e2e`. That run predates the local workflow change and does not
include the new `deployment-manifests` job; it is not CI evidence for this
remediation.

A local Compose lifecycle run finalized rounds 1–3, verified all three signed
clients in each round, and observed artifacts and confirmed on-chain
finalizations. Its separate dashboard assertion did not follow Next.js's HTTP
308 redirect and therefore failed while parsing the redirect body as JSON.
The repository CI script does follow redirects. A later attempt to run the
complete local script was stopped during image builds after discovering that it
regenerates the pre-existing ignored `datasets/sample/` directory; the script
had written its 30-image mock fixture there. Per the user's instruction, that
generated fixture is retained. The complete local Compose script therefore
does **not** count as passed for this recheck.

### Remaining limitations and decision

- No Actions run has tested the uncommitted changes. The new
  `deployment-manifests` job and all current-worktree CI results remain
  unverified.
- The full Compose E2E script did not complete successfully in this worktree.
- Local Trivy and Gitleaks binaries were unavailable; their successful checks
  in the Actions run above apply only to its recorded base commit.
- Coordinator authorization concurrency was covered with unit tests and
  SQLite/fakes, but not with a dedicated live PostgreSQL row-lock concurrency
  test.
- Independent-host WAN acceptance remains **NOT EXECUTED**.

**Phase 3B.1 remains INCOMPLETE.** Local unit/suite tests and deployment
rendering pass, but current-worktree CI, full Compose E2E, live PostgreSQL
concurrency, and independent-host WAN acceptance are not all verified. Do not
claim production readiness or proceed to Phase 4.

## Phase 3B.1 Authorization Hardening Continuation — 2026-12-08

This continuation is based on `main` at
`4b11af9b1274cf1afe20b30533f2d9dd029667a3`. The authorization hardening below
is uncommitted and has no separate commit SHA. It supersedes the earlier
statement above that PostgreSQL lifecycle concurrency had not been tested:
the focused PostgreSQL acceptance tests were run locally and **4 passed**.

### Root causes addressed

- Coordinator request and registration replay nonces were held only in
  process memory, so a coordinator restart discarded replay history.
- Authorization and client lifecycle changes could race, while registration
  or heartbeat persistence could mark a client active without rechecking the
  authoritative enrollment state.
- Concurrent API enrollment could expose database uniqueness races as server
  errors instead of idempotently returning the same identity or rejecting a
  conflicting key.

### Changes and local verification

- PostgreSQL now stores short-lived hashes of accepted request and registration
  nonces. The unique key rejects concurrent/restarted replays, and a shared
  client/federation row lock serializes authorization with lifecycle changes.
- Coordinator registration and heartbeat no longer reactivate clients and
  reject stale or unauthorized lifecycle state in production.
- Concurrent identical API enrollment resolves to one existing identity;
  conflicting client IDs or public keys return HTTP 409.
- Added the Alembic migration, PostgreSQL concurrency tests, CI PostgreSQL
  service/migration validation, and threat-model/runbook notes.
- `.venv/bin/pytest -q`: **355 passed, 5 skipped** out of 360 collected.
  Skips: one opt-in real VisDrone test and four tests requiring an explicit
  PostgreSQL test URL in this invocation. The separate local PostgreSQL
  acceptance run passed all four database-backed tests.
- `.venv/bin/pytest -q tests/unit/test_coordinator_authorization_sync.py tests/api/test_api.py`:
  **10 passed**.
- Ruff, Python compilation, offline Alembic SQL generation, and
  `git diff --check` passed. Pylance reported the two changed coordinator
  signature call sites as compatible.

### CI and outstanding acceptance

The latest available Actions run is
[47918347826](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/47918347826)
on the base commit `4b11af9b1274cf1afe20b30533f2d9dd029667a3`. Its eight
jobs passed: `python-tests`, `contract-tests`, `zk-tests`,
`deployment-manifests`, `frontend-tests`, `supply-chain`, `docker-build`, and
`compose-e2e`. It predates the uncommitted authorization/migration/workflow
changes and is **not** CI validation of those changes. No current-worktree
Actions run or run URL is available.

- Genuine VisDrone acceptance was not run: `datasets/raw/visdrone` has no
  dataset contents, and no model checkpoint is present in the repository.
- Docker daemon access was denied locally, so the current-worktree Compose E2E
  could not be rerun. The passing `compose-e2e` job above is baseline-only.
- Independent-host WAN acceptance remains **NOT EXECUTED**. Coordinator
  signing-key KMS/HSM integration and independent coordinator fencing/failover
  acceptance also remain outstanding.
- Branch protection is not configured. Local Trivy/Gitleaks tools were not
  available; the successful supply-chain job above is baseline-only.
- The new PostgreSQL migration has not yet been exercised by the current
  worktree's CI workflow; its CI migration step is unverified until a new
  Actions run executes it.

**Phase 3B.1 remains INCOMPLETE.** The local Python suite and separate
PostgreSQL concurrency tests passed, but current-worktree CI, real VisDrone,
Compose E2E, and independent-host WAN acceptance are not complete. Do not
claim production readiness or proceed to Phase 4.

## Phase 3B.1 — Real-data and deployment recheck — 2026-12-08

This recheck is based on `main` at
`4b11af9b1274cf1afe20b30533f2d9dd029667a3`. All remediation changes remain
uncommitted, so there is no remediation commit SHA. This section supersedes
the earlier statement above that VisDrone data was absent and that genuine
acceptance had not run: `datasets/raw/visdrone` resolves to the local
`VisDrone2019-DET-val` data.

### Genuine VisDrone acceptance

Executed the requested real-data command without replacing its source data:

```bash
TRUSTFL_RUN_REAL_VISDRONE=1 .venv/bin/pytest tests/integration/distributed/test_visdrone_acceptance.py -v -s
```

Result: **1 passed in 3853.48s (1:04:13)**, exit code 0, on CPU (no CUDA
device). The test produced the machine-readable evidence at
[`docs/phase12-yolo-validation-evidence.json`](./phase12-yolo-validation-evidence.json).
It records `is_simulated: false`, a verified pretrained checkpoint SHA-256,
full source and partition hashes, dependency versions, training configuration,
seeds, validation/test protocols, all per-class AP values, and parameter
deltas.

The source is a 548-image VisDrone DET validation subset with 38,759 boxes; it
is not the complete official VisDrone dataset. The manifest SHA-256 is
`f9af04b5c07bb645693f826e6a6d02d53bf9fbb00b4daf2900d4a599ee51a71d`. Source
image and annotation hashes are recorded in the evidence JSON. Sequence-level
splitting assigned 382 images to training (clients: 128, 129, 125), 83 to
validation, and 83 to test; the three splits contain 31, 22, and 23 sequence
groups, respectively. Although the requested target was 82 validation and 82
test images, whole-sequence grouping yielded 83 for each. The clients and
global evaluators use the actual manifest partition size, and every validation
evaluation covered all 83 validation images. Validation split SHA-256:
`56790f0395ef8116b2274dddbd3a0b4522c7b5e5d2f56bdf6b9cd8e2bddca2e5`.

All three validation comparisons below use that identical held-out partition
(83 images, 5,631 boxes):

| Model | mAP50 | mAP50-95 | Precision | Recall |
|---|---:|---:|---:|---:|
| Initial pretrained | 0.035609 | 0.022059 | 0.058512 | 0.113488 |
| Centralized (18 epochs) | 0.112935 | 0.055097 | 0.312295 | 0.160822 |
| Federated (6 rounds, final) | 0.078438 | 0.038641 | 0.173381 | 0.103905 |

The separately held-out 83-image test partition was evaluated after all
training and was not used for training or model selection. Test results
(mAP50, mAP50-95, precision, recall) were: initial pretrained
`0.032693, 0.018705, 0.064477, 0.120750`; centralized
`0.112489, 0.059894, 0.381590, 0.151406`; federated final
`0.073105, 0.040279, 0.188014, 0.096662`. The test split hash is recorded in
the evidence JSON and is distinct from the validation split hash.

The pretrained YOLOv8n weight digest is
`f59b3d833e2ff32e194b5bb8e08d211dc7c5bdf144b90d2c8412c47ccfc83b36`.
COCO-to-VisDrone adaptation mapped six compatible classes
(`bicycle`, `bus`, `car`, `motor`←`motorcycle`, `pedestrian`←`person`,
`truck`); four target classes (`people`, `van`, `tricycle`,
`awning-tricycle`) had no source mapping. The evidence reports 313 compatible
tensors transferred, including 36 class-head hidden and 36 mapped
class-output tensors. The initial and final model hashes differ; measured
parameter deltas were L1 `1089.663128` and L2 `5.583796`. Per-class AP50 and
AP50-95 are retained for all three models in the evidence JSON.

The benchmark ran on a 12th Gen Intel Core i7-1255U (12 logical CPUs), Python
3.11.16, PyTorch 2.15.0+cpu, torchvision 0.29.2+cpu, and Ultralytics 8.4.219.
The evidence JSON contains the complete dependency-version and training
configuration records.

### Local regression and deployment validation

- Full Python suite: **355 passed, 5 skipped**. The skips were the opt-in real
  VisDrone test and four tests requiring the explicit PostgreSQL test URL;
  genuine VisDrone acceptance then passed separately as documented above.
- PostgreSQL authorization concurrency acceptance: **4 passed** against the
  disposable PostgreSQL service.
- JavaScript: dashboard **12 passed** and production build succeeded;
  Solidity contracts **23 passed**; ZKP **8 passed**.
- Ruff, `scripts/validate_deployment.py`, `scripts/validate_supply_chain.py`,
  workflow YAML parsing, and `git diff --check` passed.
- Kustomize 5.6.0 rendered the production overlay; Helm 3.16.4 lint and
  fixture-value rendering passed; kubeconform 0.6.7 accepted **33 resources
  (33 valid, 0 invalid, 0 errors)** against Kubernetes 1.31.0. Custom
  rendered-resource checks passed for both rendered outputs.
- Trivy 0.77.0 scanned the Helm chart with
  `deploy/helm/trustfl/ci-values.yaml`; all nine templates had zero
  CRITICAL/HIGH misconfiguration findings.
- The CI-equivalent Gitleaks history scan examined 133 commits with no leaks.
  The local zizmor run reported no findings, but GitHub-API-backed checks were
  skipped because no API token was available. Python dependency audit found
  no known vulnerabilities; production npm audits found no HIGH/CRITICAL
  findings. The ZKP package audit reported 15 LOW-severity advisories, below
  the configured HIGH failure threshold.

### CI and outstanding acceptance

The latest available Actions run is
[47918347826](https://github.com/FL-Blockchain-Project-Major/trustfl/actions/runs/47918347826).
All eight jobs succeeded on base commit
`4b11af9b1274cf1afe20b30533f2d9dd029667a3`: `python-tests`,
`contract-tests`, `zk-tests`, `deployment-manifests`, `frontend-tests`,
`supply-chain`, `docker-build`, and `compose-e2e`. This run predates the
uncommitted changes documented here and is not CI evidence for the current
worktree.

- A current-worktree three-client Compose retry was started against an isolated
  synthetic `/tmp` dataset. The host failed with `100%` filesystem usage and
  only 1.1 GB free while Docker built the API/client/coordinator images with
  CUDA-enabled Python requirements. The retry exited 1 before lifecycle
  services reached acceptance; named project images and temporary E2E data
  were removed afterward. It is not evidence of a Compose pass or fail in the
  application itself.
- Independent-host WAN acceptance remains **NOT EXECUTED**; no independent
  control-plane and edge hosts have been provisioned.
- Current-worktree GitHub Actions cannot run until these changes are committed
  and pushed. No push has been made.

**Phase 3B.1 remains INCOMPLETE.** Genuine local VisDrone acceptance and
Kubernetes/Helm validation now pass, but current-worktree CI, sufficient
host capacity for a complete local Docker/Compose run, and
independent-host WAN acceptance are still required. Do not claim production
readiness or proceed to Phase 4.
