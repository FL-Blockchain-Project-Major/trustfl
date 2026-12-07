# TrustFL — Phase 13 Production Security & Distributed Deployment Acceptance Report

**Date**: 2026-11-27  
**Target**: Production Security Hardening, Multi-Process TLS + ZKP + Real YOLO Federated Lifecycle, and Recovery Validation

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
- The public release list is empty. No root `LICENSE`/`LICENCE` file is tracked in this checkout; licensing remains unresolved. GitHub branch-protection settings could not be verified because the local GitHub CLI is unauthenticated.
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
