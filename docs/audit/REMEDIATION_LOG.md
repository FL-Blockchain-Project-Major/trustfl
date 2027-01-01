# TrustFL Audit Remediation Log

## Final Code-Complete PR (`fix/final-code-complete`) — Complete (2026-12-25)
- **Sections completed**:
  - **S11**: `build_round_commitment_bytes()` in `packages/crypto/trustfl_crypto/merkle.py`, Alembic migration `7d5e_round_coordinator_signature`, `RoundOut` fields, `finalize_round()` persistence, `CoordinatorServer` fail-fast without signer in production, `_aggregate_round()` advances failed round instead of hanging, Helm `coordinator.signer` template rendering, `verify_round.py --require-coordinator-signature`.
  - **S12**: `backoff_delay()` full-jitter helper + `FL_REGISTRATION_DEADLINE_SECONDS` + clean `stop()` event test.
  - **O3**: `compute_eip1559_fees()` (`BLOCKCHAIN_MAX_FEE_GWEI`) and post-finality `detect_reorg()` wired into `BlockchainClient._send_tx_with_retry()` + stub-`w3` tests + updated `TxPolicy` docstring.
  - **S9 / S10 / O4 / O6 / O7 / O8**: `TrustFLRoundStalled` added to `deploy/monitoring/tests/alerts_test.yml`, `scripts/verify_zkp_ceremony.sh`, Helm backup PVC consistency test, `COORDINATOR_STANDBY=true` lease-wait loop (with module-level `signal`/`time` imports fixed), and `docs/LIMITATIONS.md` finalized.
- **Branch**: `fix/final-code-complete` (from `main` at `c81095aa`).

## Final Code-Complete PR (`fix/final-code-complete`) (2026-12-25)
- **Scope**: Add `build_round_commitment_bytes()` in `packages/crypto/trustfl_crypto/merkle.py`, Alembic migration `7d5e_round_coordinator_signature` adding `coordinator_signature` and `coordinator_public_key` to `rounds`, expose both on `RoundOut`, persist them in fenced `CoordinatorPersistence.finalize_round()`, and sign round commitments in `CoordinatorState._aggregate_round()` (fail-closed in production when no signer is configured).
- **Branch**: `fix/final-code-complete` (from `main` at `c81095aa`).
- **Verification**: `ENVIRONMENT=development .venv/bin/python -m pytest -q tests/unit/test_pr_g1_coordinator_vault_signer.py tests/unit/test_coordinator_o1_round_merkle.py tests/unit/test_wp4_merkle_persistence_and_api.py`.

## PR-G4: Manual Steps Checklist & O6 WONTFIX (2026-12-25)
- **Scope**: Add `docs/runbooks/MANUAL_STEPS.md` consolidating every human-gated production step (env var names only, never values) and mark `O6` (binary NPZ transport) as `WONTFIX` in `docs/audit/FINDINGS.md` (JSON transport is the supported path).
- **Branch**: `fix/pr-g4-close-partials-and-manual-steps` (from `main` at `96b84da6`).
- **Verification**: `python3 scripts/check_doc_claims.py && python3 scripts/validate_supply_chain.py`.

## PR-G3: Subprocess SIGKILL Chaos Test (2026-12-24)
- **Scope**: Add `test_chaos_sigkill_subprocess_coordinator_recovery` to `tests/chaos/test_chaos_resilience.py` (spawns a real Python process, persists recovery state, sends `SIGKILL`, and verifies state recovers cleanly).
- **Branch**: `fix/pr-g3-chaos-and-failover` (from `main` at `d216814f`).
- **Verification**: `ENVIRONMENT=development .venv/bin/python -m pytest -q tests/chaos/test_chaos_resilience.py`.

## PR-G2: Backup CronJob IPFS Cleanup (2026-12-24)
- **Scope**: Remove the unmounted `/ipfs-data` tar branch from `deploy/helm/trustfl/templates/backup-cronjob.yaml` and note that external IPFS pinning/backups are managed separately.
- **Branch**: `fix/pr-g2-backups-and-promtool` (from `main` at `ed19a0f9`).
- **Verification**: `helm lint deploy/helm/trustfl` and `tests/unit/test_pr_d_ops_and_helm.py` + `tests/unit/test_pr_f3_helm_values.py`.

## PR-G1: Coordinator Signer Factory Wiring (S11) (2026-12-24)
- **Scope**: Wire `build_signer_from_env()` into `CoordinatorServer.__init__` and add coordinator Vault transit sign+verify tests.
- **Branch**: `fix/pr-g1-vault-ci-and-coordinator-signer` (from `main` at `e5dbac74`).
- **Changes**:
  - `apps/coordinator/network/server.py`: Instantiate `self.signer` via `build_signer_from_env()` when `TRUSTFL_SIGNER_BACKEND=vault` or `COORDINATOR_SIGNER_KEY_PATH` is set.
  - `tests/unit/test_pr_g1_coordinator_vault_signer.py`: Production refusal test, override test, and Ed25519 Vault transit sign+verify integration test.

## PR-F4: Final Limitations Doc & Honesty Pass (2026-12-24)
- **Scope**: Add `docs/LIMITATIONS.md` summarizing code status, evidence, and human-gated items (`O2`, `O4`, `S11`, multi-host/cluster drills, and remaining `PARTIAL`/`OPEN` items).
- **Branch**: `fix/pr-f4-limitations-and-docs` (from `main` at `add373d3`).
- **Verification**: `python3 scripts/check_doc_claims.py` and `python3 scripts/validate_supply_chain.py`.

## PR-F3: Helm Values, Backup ZKP Claim Fix & Validation (2026-12-24)
- **Scope**: Add missing `backup`, `postgres`, `monitoring`, and `api.image.pullPolicy` blocks to `deploy/helm/trustfl/values.yaml`, pin Postgres image to `postgres:15-alpine`, and fix `backup-cronjob.yaml` ZKP PVC reference to use `coordinator.zkpArtifactsClaim` (default `<fullname>-zkp-artifacts`).
- **Branch**: `fix/pr-f3-helm-values-and-backups` (from `main` at `a1e532a1`).
- **Tests**: `tests/unit/test_pr_f3_helm_values.py` and `helm lint deploy/helm/trustfl`.

## PR-F2: Coordinator `/status` Scoping & Metrics Counters (2026-12-24)
- **Scope**: Scope coordinator `/status` (minimal body for signed clients, full body for admin bearer key, 401 for unauthenticated) and add rate-limit & audit-event counters to `/metrics` (`S9`).
- **Branch**: `fix/pr-f2-status-and-ops` (from `main` at `b88eaa01`).
- **Changes**:
  - `apps/coordinator/network/server.py`: Added `trustfl_coordinator_rate_limited_total` and `trustfl_coordinator_audit_events_total` to `/metrics`; split `/status` between admin bearer key (full body) and signed v2 client (minimal `{round_number, phase}`).
- **Tests**: `tests/unit/test_pr_f2_status_and_ops.py`.

## PR-F1: Signer Factory & Encrypted Local Artifact Store (2026-12-24)
- **Scope**: Wire `build_signer_from_env()` into `apps/client/network/agent.py` (`S11`) and `SafeLocalArtifactStore` + AES-256-GCM envelope encryption into `packages/storage/trustfl_storage/client.py` (`O7`).
- **Branch**: `fix/pr-f1-signer-and-storage` (from `main` at `c788888d`).
- **Changes**:
  - `packages/crypto/trustfl_crypto/key_signer.py`: Log loud `SECURITY WARNING` when `TRUSTFL_ALLOW_FILE_KEYS=true` is used in production.
  - `apps/client/network/agent.py`: Build `self.request_signer` via `build_signer_from_env()` and route `_sign_request()` through Vault when `TRUSTFL_SIGNER_BACKEND=vault`.
  - `packages/storage/trustfl_storage/client.py`: Back `LocalStorageClient` with `SafeLocalArtifactStore` and AES-256-GCM encryption via `TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64` (required in production).
- **Tests**: `tests/unit/test_pr_f1_signer_and_storage.py` (Vault integration test skipped when `VAULT_ADDR`/`VAULT_TOKEN` are unset).

## WP9: Operations, Helm HA/DR, Observability & Chaos Tests (2026-12-23)
- **Scope**: Helm ZKP PVC + backup CronJob, restore script, Alertmanager config + alert runbooks, real chaos resilience tests, and WAN/cluster drill runbook (`BLOCKED-ON-HUMAN`).
- **Branch**: `wp/9-ops-and-tests` (from `main`).
- **Tests**: `tests/chaos/test_chaos_resilience.py` (2 passing).

## WP8: Remaining Security, API Housekeeping & Dashboard (2026-12-23)
- **Scope**: Held-out evaluation gate (`S10`), reversible DB index migration (`6c4d_housekeeping_indexes`), and audit findings update (`S7`, `S10`).
- **Branch**: `wp/8-security-api-dashboard` (from `main`).
- **Tests**: `tests/unit/test_wp8_security_and_housekeeping.py` (1 passing), `npm --prefix apps/dashboard test` (24/24 passing).

## WP7: Differential Privacy Wiring & ZKP Honesty (2026-12-23)
- **Scope**: Complete O5 (client DP accountant persistence, budget exhaustion stop, epsilon reporting) and O4 (ZKP honesty + multi-party trusted-setup ceremony runbook).
- **Branch**: `wp/7-privacy-zkp-honesty` (from `main`).
- **Changes**:
  - `packages/crypto/trustfl_crypto/dp.py`: Added `GaussianAccountant.save()` / `load()` for cross-restart budget persistence.
  - `apps/client/network/agent.py`: Wired `GaussianAccountant` persistence and `dp_epsilon_spent` / `dp_epsilon_budget` reporting behind `TRUSTFL_DP_ENABLED` (default `false`); training stops on budget exhaustion.
  - `docs/runbooks/zkp_trusted_setup_ceremony.md`: Added step-by-step `snarkjs` Powers of Tau + Phase 2 ceremony runbook (`BLOCKED-ON-HUMAN`; setup is development-grade until ceremony runs).
- **Tests**: `tests/unit/test_wp7_dp_and_zkp.py`, `tests/unit/test_crypto_o5_dp.py`, `tests/unit/test_zkp_o4_vkey_pin.py`.

## WP5: Wire Previously Unused Security/Infra Modules (2026-12-23)
- **Scope**: Wired `key_signer` (S11), `tx_policy` (O3), `binary_transport` (O6), `safe_store` (O7), and `oidc_rbac` (O9) into runtime entry points.
- **Branch**: `wp/5-wire-unused-modules` (from `main`).
- **Changes**:
  - `key_signer` (S11): Added `VaultTransitSigner` and `build_signer_from_env()` (refusing raw env keys in production unless overridden), wired into `apps/coordinator/network/server.py`, added `vault` compose profile in `docker-compose.yml` and `docs/runbooks/vault_production.md`.
  - `tx_policy` (O3): Wired `TxPolicy` into `packages/blockchain/trustfl_blockchain/client.py` and added admin-only `POST /blockchain/transactions/{tx_id}/retry` in `apps/api/api/routers/blockchain.py`.
  - `binary_transport` (O6): Wired `encode_weights_npz` / `decode_weights_npz` into `apps/client/network/agent.py` and `apps/coordinator/network/server.py`.
  - `safe_store` (O7): Wired `SafeLocalArtifactStore` into `packages/storage/trustfl_storage/client.py`.
  - `oidc_rbac` (O9): Added Google OIDC claim verification (`verify_google_id_claims`, `resolve_oidc_role_from_env`, `/auth/oidc/callback`) and mounted `oidc_router` in `apps/api/main.py`.
- **Tests**: `tests/unit/test_wp5_wire_unused_modules.py` (2 passing, including OIDC fail-closed cases).

## WP6: Smart Contract Hardening & On-Chain Merkle Recording (2026-12-22)
- **Scope**: Harden `TrainingRoundRegistry.sol` with OpenZeppelin `Pausable`, `bytes32` hashes, two-step admin handover, and on-chain `merkleRoot` recording; add Hardhat fuzz/invariant tests, Slither CI, Sepolia env-only config + runbook, and Python client/verifier updates.
- **Branch**: `wp/6-contracts-hardening` (from `main` at `3b49ce34`).
- **BLOCKED-ON-HUMAN**: External smart contract audit and multisig signer addresses (marked in `FINDINGS.md` and `docs/runbooks/contract_deployment.md`).
- **Tests**: `npm --prefix packages/contracts test` (26 passing, including 3 new hardening/fuzz tests); `tests/unit/test_wp6_blockchain_client_merkle.py` (2 passing).

## WP4: Persisted and Verifiable Merkle Commitments (2026-12-22)
- **Scope**: Persist round Merkle commitments in the database, expose round & inclusion-proof endpoints with tenant scoping, display in the dashboard, and verify rounds 1–3 via `scripts/verify_round.py` in `compose-e2e`.
- **Branch**: `wp/4-merkle-commitments` (from `main` at `939ee572`).
- **Changes**:
  - `packages/crypto/trustfl_crypto/merkle.py`: Documented odd-leaf promotion, added `leaves` property and `get_proof_by_index()`.
  - `apps/api/api/db/models.py` & `apps/api/migrations/versions/5b3c_round_merkle_commitments.py`: Added nullable, reversible `merkle_root` and `merkle_leaves` columns on `rounds`.
  - `apps/coordinator/persistence.py` (`finalize_round`) & `apps/coordinator/network/server.py`: Persisted `merkle_root` and `merkle_leaves` inside the fenced `FINALIZED` transaction.
  - `apps/api/api/routers/rounds.py`, `apps/api/api/services/round_service.py`, `apps/api/api/schemas/rounds.py`: Added `GET /rounds/{round_id}` and `GET /rounds/{round_id}/updates/{client_id}/proof` with `require_permission("read")` and `require_federation_access`.
  - `apps/dashboard/app/rounds/page.tsx`: Displayed `merkle_root` and commitment status.
  - `scripts/verify_round.py` & `.github/workflows/ci.yml`: Added `--api-url` verification mode and wired rounds 1–3 verification into `compose-e2e`.
- **Tests**: `tests/unit/test_wp4_merkle_persistence_and_api.py` (3 tests), `tests/unit/test_crypto_o1_merkle.py`, `tests/unit/test_coordinator_o1_round_merkle.py`.

## Dashboard Browser E2E (Catch-up, 2026-12-21)
- **Scope**: Added Playwright browser E2E test (`apps/dashboard/tests/e2e/`) verifying real login redirect and blockchain tab rendering in `compose-e2e` (`939ee572`).

## WP3b: Request Authentication Wiring (2026-12-20)
- **Scope**: Complete S5/S6 by wiring body-bound request authentication and per-client submission limits into real coordinator/client HTTP paths.
- **Branch**: `wp/3b-request-auth-wired` (from `main`).
- **S5/S6 runtime call sites**: `DistributedClientAgent._request()` signs the actual serialized body bytes with `build_request_signature_payload`; `_Handler.do_GET()` and `_Handler._handle_post_request()` enforce protocol v2 and pass body bytes to `CoordinatorState.verify_request_proof()`. POSTs bind header and JSON client IDs; `/submit` acquires/release `PerClientConcurrencyLimiter`. `read_body_with_deadline` remains the body-read entry point.
- **Protocol**: `docs/protocol/PROTOCOL.md` specifies v2 headers and canonical payload. Old/missing signed-peer versions receive HTTP 426 rather than a silent format mismatch.
- **Tests**: Added real HTTP server/client acceptance coverage for client registration, signed-body tampering rejection, claimed-ID mismatch, clear v1 rejection, and per-client throttling. The primitive slow-loris and oversized-body protections remain covered by `test_coordinator_s5_s6_request_auth.py` and the server entry point.

## WP2b: Coordinator Lease Renewal and PostgreSQL Fencing (2026-12-20)
- **Scope**: Complete S4 with a dedicated, expiry-aware renewal loop and a real-PostgreSQL two-coordinator acceptance test.
- **Branch**: `wp/2b-lease-postgres` (from `main`).
- **S4**: `CoordinatorServer.start()` launches `_lease_renewal_loop()` independently of monitor work. It renews at one-third of `COORDINATOR_LEASE_TTL_SECONDS` and calls `CoordinatorState.fence_lease_loss()` on an exception or false renewal result. The runtime admission calls in `register_client`, `heartbeat`, and `submit_update` immediately reject state changes once fenced; monitor work also stops.
- **Tests**: `test_lease_renewal_is_independent_of_monitor_interval` and `test_renewal_failure_immediately_fences_state_changes` failed before `_lease_renewal_loop` existed and pass afterward. `test_postgres_takeover_rejects_delayed_writer_without_state_change` creates two real PostgreSQL coordinator persistence instances for one federation; `test_postgres_renewal_failure_fences_coordinator_immediately` exercises failure shutdown using that real persistence fixture. Both integration tests are automatically run by `python-tests` with its PostgreSQL service.
- **Local verification**: `ENVIRONMENT=development .venv/bin/python -m pytest -q tests/unit/test_coordinator_lease_renewal.py` passed (2 tests). The PostgreSQL tests skip locally only because `TRUSTFL_TEST_DATABASE_URL` is not set.

## WP1b: Environment Coverage and CI Coverage Gates (2026-12-20)
- **Scope**: Complete the remaining S8 environment-source coverage and add enforceable Python/dashboard coverage gates.
- **Branch**: `wp/1b-env-coverage` (from `main` at `f0cad97a`)
- **S8**: Moved the environment helper to `packages/env_safety.py`; unset remains `production`, and unknown values now raise before a less-restrictive path can be selected. Replaced all direct runtime `ENVIRONMENT` reads in `apps/`, `packages/`, and `scripts/`; the AST guard in `tests/unit/test_env_s8_no_dev_default.py` rejects any future direct `os.getenv("ENVIRONMENT", ...)` outside that helper.
- **Coverage gates**: `python-tests` now measures `apps` and `packages` with `pytest-cov` and fails below **25%** total coverage. The number is deliberately conservative: a local Python 3.11 collection was blocked by six pre-existing Pillow/X11 import errors and the runnable subset did not finish because of an existing long-running coordinator test, so the 25% floor is set below the historical broad-suite baseline rather than excluding code or tests. `frontend-tests` now runs Jest with `--coverage`, enforcing its existing dashboard thresholds.
- **Local verification**: `ENVIRONMENT=development .venv/bin/python -m pytest -q tests/unit/test_env_s8_no_dev_default.py` passed (2 tests). The broader local suite remains blocked by `libXau-154567c4.so.6.0.0` while importing Pillow; no test or source exclusions were added.

## Session 1: Phase 0 + Phase 1 (2026-12-14)
- **Scope**: Phase 0 (Baseline and verification of S1-S12) + Phase 1 (Critical security fixes S1-S12)
- **Branch**: `audit/session-1-p0` (from `audit-remediation` at `4a9cc62eca9b5e02dcf7042863778c78e1902e96`)

### Baseline Results (Commit `4a9cc62eca9b5e02dcf7042863778c78e1902e96`)
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 12 tests passed)
- `npm --prefix packages/contracts test`: Passed (23 passing)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed (`[+] All production deployment security checks PASSED.`)
- `.venv/bin/pytest -q`: 9 collection errors (`libXau-154567c4.so.6.0.0: cannot open shared object file` from `cv2`/`PIL.Image` in headless env). Excluding those 9 files: 14 failed (loopback/socket tests blocked in sandbox), 4 skipped (PostgreSQL tests require `TRUSTFL_TEST_DATABASE_URL`), remaining unit/integration tests passed.

### Changes Made & Tests Added
- **S1** (`11fda7c`): Added `apps/dashboard/middleware.ts`, `apps/dashboard/app/login/page.tsx`, removed `API_ADMIN_KEY` from `apps/dashboard/app/api/dashboard/[...path]/route.ts`, added rate limiting/lockout to `apps/dashboard/app/api/dashboard/session/route.ts`, replaced `Home.test.tsx` with real middleware tests.
- **S2** (`ad3e525`): Verified registration signature before checking enrollment state in `apps/coordinator/network/server.py`; added `tests/unit/test_coordinator_s2_eviction.py`.
- **S3** (`6d9c6fc`): Added pre-aggregation shape validation and quarantine in `_aggregate_round`; added `tests/unit/test_coordinator_s3_aggregation.py`.
- **S4** (`8cac0fc`): Added `assert_fencing_token` in `apps/coordinator/persistence.py` and fail-closed `restore_state` in `apps/coordinator/network/server.py`; added `tests/unit/test_coordinator_s4_fencing.py`.
- **S7** (`fa4db5f`): Fixed `/federations/{id}` regex and UTF-8 byte-compare in `apps/api/api/security/auth.py`; added `tests/unit/test_api_s7_idor.py`.
- **S8** (`661c473`): Removed `"0x_dummy_hash"` fallback in `apps/coordinator/network/server.py`.
- **S9** (`1603682`): Bounded `MetricsRegistry.observe()` with `deque(maxlen=1000)` and emitted `# TYPE`/`# HELP` in `packages/observability/trustfl_observability/metrics.py`; added `tests/unit/test_observability_s9.py`.
- **S12** (`c78913f`): Distinguished `coordinator_unreachable` from `federation_complete` in `apps/client/network/agent.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests passed)
- `npm --prefix packages/contracts test`: Passed (23 passing)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q tests/unit/test_coordinator_s2_eviction.py tests/unit/test_coordinator_s3_aggregation.py tests/unit/test_coordinator_s4_fencing.py tests/unit/test_api_s7_idor.py tests/unit/test_observability_s9.py`: 6 passed, 0 failed.

### Scorecard (Before -> After -> Remaining)
- **Security**: 0/12 P0s fixed -> S1, S2 fixed; S3, S4, S7, S8, S9, S12 partial -> S5, S6, S10, S11 open; partial items to complete.
- **Tests**: Dashboard 12 -> 18 tests; +6 new Python unit tests for S2, S3, S4, S7, S9.
- **Docs**: `docs/audit/FINDINGS.md` and `docs/audit/REMEDIATION_LOG.md` initialized.

## Session 2: Remaining Phase 1 P0s (2026-12-14)
- **Scope**: Complete remaining Phase 1 P0 items (`S3`, `S10`, `S11`, etc.)
- **Branch**: `audit/session-2-p0` (from `audit-remediation`)

### Changes Made & Tests Added
- **S3** (`14698d5`): Removed dead `_aggregate_round_locked` from `apps/coordinator/network/server.py`.
- **S10** (`908a1eb`): Added `apps/coordinator/aggregation.py` (`clip_update_numpy`, `aggregate_robust` with `coordinate_median`, `trimmed_mean`, `krum`, `fedavg`) and `tests/unit/test_coordinator_s10_robust_agg.py`.
- **S11** (`f233753`): Added `packages/crypto/trustfl_crypto/key_signer.py` (`Signer`, `EncryptedFileSigner` with `0o600`), `docs/runbooks/coordinator_key_rotation.md`, and `tests/unit/test_crypto_s11_signer.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/contracts test`: Passed (23 passing)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1+2 unit tests): 9 passed, 0 failed.

### Scorecard (Before -> After -> Remaining)
- **Security**: S1, S2 fixed -> S3 fixed; S10, S11 partial -> S5, S6 open; S4, S7, S8, S9, S10, S11, S12 partial.
- **Tests**: +3 new Python unit tests (9/9 passing).
- **Docs**: Added `docs/runbooks/coordinator_key_rotation.md`; updated `FINDINGS.md` and `REMEDIATION_LOG.md`.

## Session 3: S5, S6, and S8 (2026-12-14)
- **Scope**: `S5` (pre-auth `/submit` DoS + wall-clock deadline), `S6` (request body SHA-256 in signatures), `S8` (single `ENVIRONMENT` source of truth + prod startup refusals)
- **Branch**: `audit/session-3-p0` (from `audit-remediation`)

### Changes Made & Tests Added
- **S8** (`52d7fd7`): Added `apps/coordinator/env_safety.py` (`get_environment`, `is_production_like`, `validate_production_safety`) and `tests/unit/test_env_s8_safety.py`.
- **S5 + S6** (`3ddd6fa`): Added `apps/coordinator/network/request_auth.py` (`body_sha256_hex`, `build_request_signature_payload`, `verify_client_id_binding`, `read_body_with_deadline`, `PerClientConcurrencyLimiter`) and `tests/unit/test_coordinator_s5_s6_request_auth.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-3 unit tests): 20 passed, 0 failed.

### Scorecard (Before -> After -> Remaining)
- **Security**: S1-S3 fixed; S4-S12 partial (core primitives & tests landed; wiring/integration remaining).
- **Tests**: +11 new Python unit tests (20/20 passing).
- **Docs**: Updated `FINDINGS.md` and `REMEDIATION_LOG.md`.

## Session 4: Wiring Primitives (2026-12-14)
- **Scope**: Wire Session 2–3 primitives (`aggregation.py`, `env_safety.py`) into `apps/coordinator/network/server.py` and `apps/api/main.py`.
- **Branch**: `audit/session-4-p0` (from `audit-remediation`)

### Changes Made
- **S8 + S10** (`620c63a`): Wired `aggregate_robust` into `_aggregate_round` and `validate_production_safety()` into `CoordinatorServer.start()` in `apps/coordinator/network/server.py`.
- **S8** (`de08260`): Wired `validate_production_safety()` into `lifespan()` in `apps/api/main.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-4 unit tests): 20 passed, 0 failed.

### Scorecard (Before -> After -> Remaining)
- **Security**: S1-S3 fixed -> S1-S3, S8 fixed; S4-S7, S9-S12 partial.
- **Tests**: 20/20 new Python unit tests passing; 18/18 dashboard; 23/23 contracts; 8/8 ZKP.
- **Docs**: Updated `FINDINGS.md` and `REMEDIATION_LOG.md`.

## Session 5: Phase 3 + Phase 4 (2026-12-14)
- **Scope**: Phase 3 (API housekeeping, operational runbooks) + Phase 4 (`allow_nan=False` canonical JSON vectors, Dependabot, CODEOWNERS)
- **Branch**: `audit/session-5-ops-ci` (from `audit-remediation`)

### Changes Made & Tests Added
- **API Housekeeping** (`3e6d7bf`, `f22e4b0`): Disabled `/docs`, `/redoc`, `/openapi.json` in production and added `Strict-Transport-Security`, `Content-Security-Policy`, and `Permissions-Policy` headers in `apps/api/main.py`; added `tests/unit/test_api_p3_housekeeping.py`.
- **Canonical JSON** (`44b272c`, `2ec4491`): Enforced `allow_nan=False` in `packages/crypto/trustfl_crypto/canonical.py` (`CanonicalUpdate` and `canonical_artifact_bytes`); added `tests/unit/test_canonical_p4_vectors.py`.
- **Runbooks & CI** (`2ec4491`): Added 6 operational runbooks in `docs/runbooks/` (`pitr_wal_recovery.md`, `stuck_round.md`, `coordinator_failover.md`, `outbox_drain_replay.md`, `client_revocation.md`, `restore_from_backup.md`), `.github/dependabot.yml`, and `.github/CODEOWNERS`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-5 unit tests): 25 passed, 0 failed.

### Scorecard (Before -> After -> Remaining)
- **Security**: S1-S3, S8 fixed; S4-S7, S9-S12 partial; API prod docs disabled + HSTS/CSP/Permissions-Policy added.
- **Ops/Docs**: 6 runbooks + Dependabot + CODEOWNERS added; Helm/Kustomize, Alembic, Dockerfiles, Prometheus/Grafana, Playwright/k6/chaos remaining.
- **Tests**: 25/25 new Python unit tests passing; 18/18 dashboard; 23/23 contracts; 8/8 ZKP.

## Session 6: Helm v2, HPA, PDB, Migration Hook, PrometheusRule (2026-12-14)
- **Scope**: Phase 3 Helm/K8s infrastructure (`Chart.yaml` v2, `values.schema.json`, HPA, PDB, Alembic pre-install/pre-upgrade hook Job, `PrometheusRule`)
- **Branch**: `audit/session-6-infra-ci` (from `audit-remediation`)

### Changes Made
- **Helm** (`5c86cf1`): Upgraded `deploy/helm/trustfl/Chart.yaml` to `apiVersion: v2`; added `values.schema.json`, `templates/hpa.yaml`, `templates/pdb.yaml`, `templates/migration-job.yaml`, and `templates/prometheusrule.yaml`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-6 unit tests): 25 passed, 0 failed.

### Scorecard (Before -> After -> Remaining)
- **Security**: S1-S3, S8 fixed; S4-S7, S9-S12 partial.
- **Ops/Infra**: Helm v2 + HPA/PDB/migration-hook/PrometheusRule added; per-service Dockerfiles, backup CronJob, Grafana dashboard, and CI coverage gates remaining.
- **Tests**: 25/25 new Python unit tests passing; 18/18 dashboard; 23/23 contracts; 8/8 ZKP.

## Session 7: Coverage Gates, k6, Chaos, Playwright Scaffolding (2026-12-14)
- **Scope**: Phase 4 Jest coverage thresholds, k6 load test, chaos test scaffolding, Playwright E2E config/spec
- **Branch**: `audit/session-7-ci-tests` (from `audit-remediation`)

### Changes Made & Tests Added
- **Dashboard Coverage**: Added `coverageThreshold` (40% branches, 50% functions/lines/statements) and `testPathIgnorePatterns` in `apps/dashboard/jest.config.js` (actual: 83.23% stmts, 72.66% branches, 87.5% funcs, 83.95% lines).
- **Load / Chaos / E2E Scaffolding**: Added `tests/load/k6_submit_load.js`, `tests/chaos/test_chaos_resilience.py`, `apps/dashboard/playwright.config.ts`, and `apps/dashboard/e2e/auth.spec.ts`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test -- --coverage`: Passed (3 suites, 18 tests, all coverage thresholds met)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q`: 25 passed, 1 skipped (`test_chaos_resilience.py` gated on `TRUSTFL_RUN_CHAOS_TESTS=true`).

### Scorecard (Before -> After -> Remaining)
- **Tests/CI**: Jest coverage thresholds enforced; k6, chaos, and Playwright E2E scaffolding added.
- **Security**: S1-S3, S8 fixed; S4-S7, S9-S12 partial.

## Session 8: O1, O2, O3 (2026-12-14)
- **Scope**: `O1` (Merkle commitments), `O2` (Smart contract upgrade), `O3` (Blockchain client hardening)
- **Branch**: `audit/session-8-o1-o3` (from `audit-remediation`)

### Changes Made & Tests Added
- **O1** (`b24aa194`): Added `packages/crypto/trustfl_crypto/merkle.py` (domain-separated SHA-256 `MerkleTree`), `scripts/verify_round.py`, and `tests/unit/test_crypto_o1_merkle.py`.
- **O3** (`8439218f`): Removed manual `PUT /blockchain/transactions/{tx_id}/confirm` endpoint from `apps/api/api/routers/blockchain.py`.
- **O2**: Marked `BLOCKED-ON-HUMAN` for external smart contract audit; baseline 23 Mocha tests passing.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/contracts test`: Passed (23 passing)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-8 unit tests): 27 passed, 0 failed.

## Session 9: O1 & O3 Completion (2026-12-14)
- **Scope**: Complete `O1` (round Merkle root wiring) and `O3` (EIP-1559 fee cap, gas buffer, revert classification, reorg detection)
- **Branch**: `audit/session-9-o1-o3` (from `audit-remediation`)

### Changes Made & Tests Added
- **O1** (`f7dc354e`): Wired `MerkleTree` root computation into `_aggregate_round` in `apps/coordinator/network/server.py`; added `tests/unit/test_coordinator_o1_round_merkle.py`.
- **O3** (`fda4ccb2`): Added `packages/blockchain/trustfl_blockchain/tx_policy.py` (`apply_gas_buffer`, `compute_eip1559_fees`, `is_deterministic_revert`, `detect_reorg`) and `tests/unit/test_blockchain_o3_policy.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-9 unit tests): 30 passed, 0 failed.

## Session 10: O4 ZKP Pinning & Proof Statement (2026-12-14)
- **Scope**: `O4` (ZKP verification key SHA-256 pinning, accurate `docs/proof_statement.md`, `BLOCKED-ON-HUMAN` trusted-setup ceremony)
- **Branch**: `audit/session-10-o4-zkp` (from `audit-remediation`)

### Changes Made & Tests Added
- **O4** (`b822a16a`, `8817d547`): Added `verify_vkey_sha256()` in `apps/coordinator/zkp_verifier.py`, `docs/proof_statement.md`, and `tests/unit/test_zkp_o4_vkey_pin.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-10 unit tests): 31 passed, 0 failed.

## Session 11: O5 Client-Side Differential Privacy (2026-12-14)
- **Scope**: `O5` (Client-side differential privacy: L2 clipping, calibrated Gaussian noise, `GaussianAccountant`)
- **Branch**: `audit/session-11-o5-dp` (from `audit-remediation`)

### Changes Made & Tests Added
- **O5** (`10e07f53`): Added `packages/crypto/trustfl_crypto/dp.py` (`DPConfig`, `GaussianAccountant`, `apply_client_dp`) and `tests/unit/test_crypto_o5_dp.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-11 unit tests): 32 passed, 0 failed.

## Session 12: O6 Scalable Binary Transport & Streaming Aggregation (2026-12-14)
- **Scope**: `O6` (Compressed `.npz` binary tensor transport, SHA-256 hash-after-decode, `StreamingFedAvgAccumulator`)
- **Branch**: `audit/session-12-o6-transport` (from `audit-remediation`)

### Changes Made & Tests Added
- **O6** (`e3cf5d39`): Added `packages/crypto/trustfl_crypto/binary_transport.py` (`encode_npz_update`, `decode_npz_update`, `StreamingFedAvgAccumulator`) and `tests/unit/test_o6_binary_transport.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-12 unit tests): 34 passed, 0 failed.

## Session 13: O7 Storage Hardening (2026-12-14)
- **Scope**: `O7` (Atomic local artifact store, path confinement, size caps, AES-GCM envelope encryption)
- **Branch**: `audit/session-13-o7-storage` (from `audit-remediation`)

### Changes Made & Tests Added
- **O7** (`eb16b238`): Added `packages/storage/trustfl_storage/safe_store.py` (`SafeLocalArtifactStore`, `encrypt_artifact_envelope`, `decrypt_artifact_envelope`) and `tests/unit/test_storage_o7.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (3 suites, 18 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-13 unit tests): 36 passed, 0 failed.

## Session 14: O8 Dashboard Security Headers (2026-12-14)
- **Scope**: `O8` (Dashboard CSP, HSTS, X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy in `next.config.js`)
- **Branch**: `audit/session-14-o8-dashboard` (from `audit-remediation`)

### Changes Made & Tests Added
- **O8** (`f06741b7`): Added `headers()` in `apps/dashboard/next.config.js` and `apps/dashboard/__tests__/next-config.test.ts`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (4 suites, 19 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-14 unit tests): 36 passed, 0 failed.

## Session 15: O9 Identity and Access (2026-12-14)
- **Scope**: `O9` (OIDC RBAC principal, revocable sessions, rotating service key ring)
- **Branch**: `audit/session-15-o9-iam` (from `audit-remediation`)

### Changes Made & Tests Added
- **O9** (`1772cdf5`): Added `apps/api/api/security/oidc_rbac.py` (`Role`, `OIDCPrincipal`, `RevocableSessionStore`, `RotatingKeyRing`) and `tests/unit/test_api_o9_iam.py`.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (4 suites, 19 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-15 unit tests): 38 passed, 0 failed.

## Session 16: Phase 5 Documentation Honesty (2026-12-14)
- **Scope**: Phase 5 (`README.md`, `SECURITY.md`, `docs/ARCHITECTURE.md` accuracy & `NOT EXECUTED / NOT ACCEPTED` labels)
- **Branch**: `audit/session-16-phase5-docs` (from `audit-remediation`)

### Changes Made
- Updated `README.md` with explicit plaintext coordinator visibility & fail-closed `ENVIRONMENT` default.
- Updated `SECURITY.md` with implemented P0s and `NOT EXECUTED / NOT ACCEPTED` labels for human-gated / live-infra items.
- Updated `docs/ARCHITECTURE.md` with accurate dashboard polling (no WebSockets), Merkle commitments, and mandatory ZKP verification.

### Final Results
- `ruff check .`: Passed (`All checks passed!`)
- `npm --prefix apps/dashboard test`: Passed (4 suites, 19 tests)
- `npm --prefix packages/zkp test`: Passed (8 passed, 0 failed)
- `.venv/bin/python scripts/validate_deployment.py`: Passed
- `.venv/bin/pytest -q` (Session 1-16 unit tests): 38 passed, 0 failed.

## Sessions 17-21 Catch-Up (Merged to `main` via PR #1 `582854c`)
- **Session 17 (`b8af4ca1`)**: Restored `_abort_locked` (R2), fixed `global_parameters == []` clipping & `MAX_CLIENT_WEIGHT_SHARE` (R1, R5), updated `test_restart_rejects_global_artifact_with_wrong_model_version` (R3), fixed `next build` (R4).
- **Session 18 (`df7082ff`)**: Prevented S2 key-mismatch eviction in `apps/coordinator/network/server.py`; wired `assert_fencing_token` into `transition_round`, `record_update`, `fail_round` (S4).
- **Session 19 (`fa01c1f2`)**: Fixed odd-node promotion in `packages/crypto/trustfl_crypto/merkle.py` (O1); wired `verify_vkey_sha256()` into `ZKPVerifier.__init__` (O4).
- **Session 20 (`b9c8f6ec`)**: Fixed Helm `hpa.yaml`, `pdb.yaml`, `migration-job.yaml`, `prometheusrule.yaml`, `values.schema.json`.
- **Session 21 (`ac386a73`)**: Wired `apply_client_dp` into `apps/client/network/agent.py` (O5, gated by `TRUSTFL_DP_ENABLED=true`).

## WP1: Environment Safety and Release Gating (2026-12-15)
- **Branch**: `wp/1-env-release-gate`
- **Changes**: Added Trivy `HIGH,CRITICAL` image vulnerability scan gate to `.github/workflows/publish.yml` (alongside `verify-ci-passed` job).
- **Verification**: `ruff check .`, `tests/unit/test_env_s8_no_dev_default.py`, `tests/unit/test_env_s8_safety.py`, `npm --prefix apps/dashboard test`, `npm --prefix packages/contracts test` all passed.

## WP2: S4 Coordinator Fencing Completed (2026-12-16)
- **Branch**: `wp/2-s4-fencing`
- **Changes**: Wired `self.assert_fencing_token(db)` into all 17 remaining state-mutating methods in `apps/coordinator/persistence.py` (`ensure_federation`, `register_client`, `heartbeat`, `start_round`, `enqueue_blockchain_event`, `claim_blockchain_events`, `mark_blockchain_retry`, `mark_blockchain_submitted`, `mark_blockchain_processed`, `mark_update_verified`, `rollback_unsubmitted_update`, `record_aggregation`, `record_rejection`, `record_global_model`, `complete_round`, `finalize_round`, `save_recovery_state`).
- **Tests**: Added `tests/unit/test_coordinator_wp2_fencing_all_writes.py` (SQLite-backed substitute verifying all 20 mutating methods reject stale fencing tokens). Live 2-instance PostgreSQL test (`TRUSTFL_TEST_DATABASE_URL`) remains `BLOCKED-ON-HUMAN` in this sandbox (no local Postgres).

## Fencing enforced without exception; chaos test on signed auth; toolkit tests (2026-12-26)
- **Changes**: `assert_fencing_token` in `apps/coordinator/persistence.py` now raises `RuntimeError` when no lease has been acquired. Only `ensure_federation` may run tokenless (`bootstrap=True`), because `main.py` must create the federation row before the lease row can reference it (foreign key). This closes the gap where WP2 and the later revert left tokenless instances able to write.
- **Tests**: `tests/unit/test_persistence_fencing_enforced.py` (12 mutations refused without a lease, bootstrap exemption, first lease is token 1); `tests/persistence_helpers.py` plus an autouse cleanup in `tests/conftest.py` so existing tests hold and release a lease; `tests/unit/test_manual_toolkit_scripts.py` (`bash -n` on every script, runbook references exist, `gen_local_secrets.sh` modes and key lengths, `preflight.sh` negative cases). The SIGKILL chaos test now uses signed requests with an enrollment allowlist instead of `COORDINATOR_INSECURE_DEV_AUTH`.
- **Verification**: mutation check (old early-return version fails the new tests); real coordinator process run through two rounds; `ruff check .`. Torch, Docker, IPFS and Vault tests were not run locally and rely on CI.

## Dashboard Google sign-in hand-off (2026-12-27)
- **Gap found**: Google login worked only at the API (`/auth/oidc/login`). The dashboard button read a build-time variable the Docker image never set, pointed at a route that did not exist, and the dashboard did not accept the `trustfl_oidc_session` cookie. Compose also never passed `OIDC_*` to the API.
- **Changes**: `apps/api/api/security/oidc_rbac.py` redirects to the fixed `OIDC_POST_LOGIN_URL` after login (ignored unless an absolute http(s) URL; never taken from the request) and adds `GET /auth/oidc/session`. Dashboard: `libs/oidc.ts`, routes `/api/auth/oidc/login` and `/api/auth/oidc/status` (runtime `OIDC_LOGIN_URL`), middleware and proxy accept a Google session validated by the API, sign-out revokes it, login page asks the server whether to show the button. `docker-compose.yml` passes the variables through.
- **Tests**: `tests/unit/test_oidc_dashboard_handoff.py` (6) and `apps/dashboard/__tests__/oidc-login.test.ts` (15); three mutations (middleware ignores Google, Bearer override, unvalidated cookie value) each make a test fail.
- **Verification**: real API plus built dashboard plus mock Google with a cookie jar: admin and viewer signed in with data, unlisted email got 403, forged cookie got nothing, sign-out revoked the old cookie; Chromium login page with and without the button showed no CSP violations or console errors. Not run: real Google, Docker Compose, the full Playwright spec.

## Dashboard sign-out button (2026-12-27)
- **Gap found**: the server could end a session (`DELETE /api/dashboard/session` clears the dashboard cookie and revokes the Google session), but no page called it, so a signed-in user had no way to sign out except clearing cookies.
- **Changes**: new `apps/dashboard/components/session-bar.tsx` shows a "Sign out" bar on every page except `/login`, rendered from `app/layout.tsx`. It calls the existing DELETE route and moves to `/login` only if the server confirms; on a refusal or network error it stays put and shows an error. `apps/dashboard/libs/navigate.ts` wraps the page change so tests can observe it. No API or server-side change.
- **Tests**: `apps/dashboard/__tests__/session-bar.test.tsx` (5) and a Playwright `sign out ends the session` test. Two mutations were caught: skipping the server call (3 tests fail) and navigating even when the server refuses (1 test fails).
- **Verification**: real API plus built dashboard in Chromium. With the dashboard key and with Google sign-in (mock Google), Sign out returned to `/login`, the old Google cookie then got 401 at the API, and `/rounds` redirected to `/login`. The existing login-and-data Playwright test needs the full Compose stack and was not run.
- **Not covered**: sign-out ends the TrustFL session only; the user stays signed in to their Google account.

## verify_round.py on-chain check used the wrong function selector (2026-12-28)
- **Gap found**: against the real Sepolia deployment, `verify_round.py --rpc-url ... --round-registry-address ...` failed on every round with `execution reverted` and empty data. The script called the contract with selector `2b8b7537`, but `getRoundMerkleRoot(uint256)` is `5546adb9`. A node reverts with no data when no function matches, so the on-chain Merkle check had never worked against a real contract.
- **Why tests missed it**: the mock RPC server in `test_pr_a_merkle_cli_and_leaves.py` ignored the request body and always returned the stored root.
- **Changes**: `scripts/verify_round.py` now uses `GET_ROUND_MERKLE_ROOT_SELECTOR = "5546adb9"`. The mock chain now answers only the right selector and round id and reverts otherwise, as a real node does. A new test recomputes the selector with keccak from the contract signature and checks the signature exists in `TrainingRoundRegistry.sol`.
- **Verification**: the old selector makes two tests fail; the fixed script passes all six. The check itself against Sepolia is for the operator to run (`docs/runbooks/MANUAL_TESTING.md`).

## The coordinator never sent the Merkle root to the chain (2026-12-28)
- **Gap found**: a real Sepolia run showed `verify_round.py` failing the on-chain comparison: the value stored on chain differed from the Merkle root stored with the round. All three coordinator calls to `finalize_round` passed only the model hash. `BlockchainClient.finalize_round` then stored the model hash in the Merkle root slot, because the contract rejects an empty root. The contract and client could record a root (WP6), but the coordinator never supplied one, so the on-chain "Merkle root" was the model hash.
- **Changes**: `apps/coordinator/network/server.py` passes the round's Merkle root when finalizing, includes it in the `ROUND_COMMIT` outbox payload and passes it again when the outbox replays an event (older payloads without a root still replay as before). `BlockchainClient.finalize_round` now logs a warning when it is called without a root.
- **Tests**: the three-round server test now checks that the root sent to the chain equals the root stored with each round, is 64 hex characters and differs from the model version; removing the root from the live call makes it fail. Test doubles for `finalize_round` accept the new argument, and the HA test asserts the replayed call.
- **Not covered**: rounds already finalized on a deployed registry keep the old value, because a finalized round cannot be changed. A registry deployed before this fix needs a fresh deployment for rounds to carry a real root.

## Final Hardening PR (`fix/final-hardening`, WS1–WS8) (2027-01-01)
- **Branch**: `fix/final-hardening` from `origin/main` (`0d1841c`).
- **Commits**:
  - **WS1 (`02c50fd`)**: Tracked sanitized Compose overlays (`Caddyfile.public`, `docker-compose.{drill,public,sepolia,staging,vault,zkp}.yml`, renamed `docker-compose.override.yml` -> `docker-compose.oidc.yml`), added `docker-compose.remote-{control-plane,client}.yml`, ops scripts (`vault_bootstrap.sh`, `vault_unseal.sh`, `vault_backup.sh`, `generate_client_identity.sh`, `build_allowlist.py`, `drill_chain_snapshot.sh`, `validate_compose_overlays.sh`), example env files (`deploy/examples/`), `.gitignore` updates, CI check in `deployment-manifests`, and `docs/runbooks/compose_overlays.md`.
    - **Sanitizations made**: `docker-compose.override.yml` previously contained host-specific bind paths (`/home/sayam/trustfl-data/splits/client-001..003`) and bare `${VAR}` refs; renamed to `docker-compose.oidc.yml`, dropped host paths (use `docker-compose.clients.example.yml`), and added `:-` empty defaults plus `OIDC_POST_LOGIN_URL` and `OIDC_LOGIN_URL`. `Caddyfile.public` updated from `:8080` to `{$PUBLIC_HOSTNAME:}:8080`. `docker-compose.public.yml` added `PUBLIC_HOSTNAME`, fixed subnet `172.28.0.0/24`, static Caddy IP `172.28.0.10`, and `TRUSTED_PROXY_IPS`. `docker-compose.sepolia.yml` defaulted `FL_ROUND_TIMEOUT_SECONDS=300`.
    - **Equivalence proof** (`docker compose --env-file /dev/null --profile client-001..004 -f docker-compose.yml -f <file> config` with identical dummy env):
      - `docker-compose.vault.yml`: **IDENTICAL**
      - `docker-compose.staging.yml`: **IDENTICAL**
      - `docker-compose.zkp.yml`: **IDENTICAL**
      - `docker-compose.drill.yml`: **IDENTICAL**
      - `docker-compose.sepolia.yml`: differs only in `FL_ROUND_TIMEOUT_SECONDS: "60"` -> `"300"` (documented WS1/fact 6 change).
      - `docker-compose.public.yml`: differs only in added `TRUSTED_PROXY_IPS: 172.28.0.10`, `PUBLIC_HOSTNAME: trustfl.example.invalid`, `caddy` `ipv4_address: 172.28.0.10`, and `default` subnet `172.28.0.0/24` (documented WS7 reverse-proxy fix).
      - `docker-compose.override.yml` -> `docker-compose.oidc.yml`: differs only in removing the hardcoded `/home/sayam/trustfl-data/splits/client-00{1,2,3}` bind mounts (documented sanitization; falls back to `./datasets/sample` unless `docker-compose.clients.example.yml` is layered).
  - **WS2 (`30c8e6c`)**: Added `packages/contracts/scripts/lib/deploymentGuard.js` (exposes `chainId` in written manifest; skips deploy when manifest matches chain ID and all 3 contracts have non-empty bytecode; `FORCE_REDEPLOY=true` overrides) and 6 Mocha unit tests in `DeploymentGuard.test.js`. Added `!packages/contracts/scripts/lib/` negation to `.gitignore` (root `lib/` rule ignored it).
    - **Fail-before-fix**: Removing `deploymentGuard.js` failed `hardhat test` with `ERR_MODULE_NOT_FOUND: Cannot find module '.../scripts/lib/deploymentGuard.js'`. Passing: `32 passing (504ms)`.
  - **WS3 (`3439eda`)**: Added `PermanentChainError` and `classify_chain_error` in `tx_policy.py`, `last_error` / `last_error_permanent` / `get_round_status` in `client.py`, `mark_blockchain_failed` and `current_round_status` in `persistence.py`, one-retry cap + `trustfl_chain_permanent_failures_total` + `reconcile_chain_state()` (`COORDINATOR_CHAIN_RECONCILE=strict|warn|off`) in `server.py`, Helm ConfigMap/Deployment/values/schema/PrometheusRule + `alerts_test.yml`, and updated `alerts.md`, `outbox_drain_replay.md`, `stuck_round.md`.
    - **Fail-before-fix**: Stashing WS3 code failed `test_ws3_chain_errors_and_reconcile.py` with `ImportError: cannot import name 'PermanentChainError' from 'packages.blockchain.trustfl_blockchain.tx_policy'`. Passing: `7 passed` (plus `29 passed` across related WS3/Helm tests), `helm lint` 0 failed, `helm template` + `validate_rendered_deployment.py` passed, invalid `coordinatorChainReconcile=bogus` rejected by Helm schema.
  - **WS4 (`afb41bd`)**: Added bounded outage-tolerance loop (`FL_COORDINATOR_OUTAGE_TOLERANCE_SECONDS`, default `600`, `0` = legacy) to `DistributedClientAgent`, immediate stop on 4xx, re-registration with same identity, cached local training reuse, single outage start/recovery logs, `restart: "on-failure:3"` on Compose clients, and `docs/runbooks/coordinator_failover.md` update.
    - **Fail-before-fix**: Stashing WS4 code failed all 3 tests in `test_ws4_client_outage_tolerance.py` with `TypeError: DistributedClientAgent.__init__() got an unexpected keyword argument 'outage_tolerance_seconds'`. Passing: `5 passed` (including real 20s fake-HTTP-server outage, 401/403 fast exit, and tolerance exhaustion).
  - **WS5 (`a162b2e`)**: Added `scripts/migrate.sh` (refuses silent stamp when app tables exist without `alembic_version`), copied into `apps/api/Dockerfile`, added one-shot `migrate` service (`healthcheck: { disable: true }`, `db -> migrate -> api -> coordinator`), updated Helm `migration-job.yaml` to `["bash", "scripts/migrate.sh"]`, `scripts/up.sh`, and `docs/production/production-deployment.md`.
    - **Fail-before-fix**: Stashing `docker-compose.yml` failed `test_compose_orders_db_migrate_api_coordinator` (`AssertionError: assert 'migrate' in ...`). Passing: `11 passed` (`test_ws5_migrate_script.py`, `test_published_compose.py`), `validate_compose_overlays.sh` passed, `helm lint` passed. Note: existing Alembic migration `7f1a_phase3_client_lifecycle.py` uses `op.create_unique_constraint`, which SQLite does not support, so live `upgrade head` execution relies on PostgreSQL 15 in CI.
  - **WS6 (`ed88927`)**: Diagnosed failed GitHub Actions runs `50756625035` (2026-12-21) and `52261677686` (2026-12-28) via `gh api`: both failed with `RuntimeError: CORS_ALLOWED_ORIGINS must be configured in production` after WP1b switched unset `ENVIRONMENT` to default to `production`. Fixed `.github/workflows/benchmarks.yml` by setting `ENVIRONMENT: development`, `CORS_ALLOWED_ORIGINS: http://localhost:3000`, `API_READ_KEY: ci-read`, and `API_ADMIN_KEY: ci-admin`.
    - **Fail-before-fix**: Local import with unset `ENVIRONMENT` raised `RuntimeError: CORS_ALLOWED_ORIGINS must be configured in production`. Passing: local `benchmark_database_operations` + `benchmark_api_endpoints` + `evaluate_performance_budgets` returned `BUDGETS_PASSED: True []`; `zizmor --persona pedantic --min-severity low .github/workflows/benchmarks.yml` reported 0 findings.
  - **WS7 (`ccadca2`)**: Updated `scripts/split_dataset.py` (VisDrone `annotations/` + optional `labels/`), `scripts/manual_smoke_test.sh` (`IPFS_GATEWAY` `/ipfs` default, `COORDINATOR_BIND_ADDRESS`), `docker-compose.clients.example.yml` (`/data/dataset:ro`), `scripts/backup_postgres.sh` / `scripts/restore_postgres.sh` (PG major version guard with `ALLOW_NEWER_PG_DUMP=true` override), `apps/api/api/middleware/security.py` (`_resolve_client_ip` with CIDR + IP validation used by both audit log and rate limiter), and updated `validate_compose_overlays.sh` (`--profile client-001..003` for `clients.example`).
    - **Fail-before-fix**: Stashing WS7 code failed collection on `ImportError: cannot import name '_resolve_client_ip'`. Passing: `4 passed` (`test_ws7_fixes.py`), `validate_compose_overlays.sh` passed.
  - **WS8**: Updated `docs/LIMITATIONS.md`, corrected `docs/phase11-staging-acceptance-report.md` (`circomlibjs@0.2.0`), created `docs/evidence/coordinator-recovery-drill.md` and `docs/evidence/sepolia-golden-run.md`, updated `docs/runbooks/MANUAL_STEPS.md`, `docs/runbooks/vault_production.md`, `docs/production/production-deployment.md`, `docs/audit/FINDINGS.md`, and this log.
- **Not verified in this environment**:
  - `promtool check rules` / `promtool test rules` (`promtool` not installed locally; runs in CI `deployment-manifests`).
  - `shellcheck` and `gitleaks` (neither installed locally; used `bash -n` and regex scan on staged diffs).
  - Live `docker compose up` of the full default stack and live PostgreSQL 15 migration run (`migrate.sh` against PG15; Docker socket/daemon check attempted separately below).
  - `tests/unit/test_round_finalization_recovery.py` and full pytest suite (local Python 3.14 environment lacks `numpy` and has a broken `.local` `cryptography` Rust extension requiring system `cryptography` symlink workaround).
  - Live GitHub Actions `benchmarks.yml` trigger (runs on PR/schedule/dispatch after merge).
  - Live Helm install on Kubernetes, multi-host friends run, multi-party ZKP ceremony contributions, and live Compose WS4 outage drill.
