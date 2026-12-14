# TrustFL Audit Findings

| ID | Severity | Component | Status | Evidence | Fix Commit | Verification |
|---|---|---|---|---|---|---|
| S1 | P0 | `apps/dashboard` | FIXED | No `middleware.ts`; `API_ADMIN_KEY` in proxy; placeholder `Home.test.tsx`. | `11fda7c` | `npm --prefix apps/dashboard test` (18/18 passed) |
| S2 | P0 | `apps/coordinator/network/server.py` | FIXED | `_deactivate_local_identity` called before signature verification. | `ad3e525` | `.venv/bin/pytest -q tests/unit/test_coordinator_s2_eviction.py` |
| S3 | P0 | `apps/coordinator/network/server.py` | FIXED | Shape validation + quarantine added in `_aggregate_round`; dead `_aggregate_round_locked` removed. | `6d9c6fc`, `14698d5` | `.venv/bin/pytest -q tests/unit/test_coordinator_s3_aggregation.py` |
| S4 | P0 | `apps/coordinator` (`persistence.py`, `server.py`) | PARTIAL | `assert_fencing_token` + fail-closed `restore_state` added; dedicated renewal thread + 2-instance Postgres test remaining. | `8cac0fc` | `.venv/bin/pytest -q tests/unit/test_coordinator_s4_fencing.py` |
| S5 | P0 | `apps/coordinator/network/server.py` | CONFIRMED | `/submit` reads/parses up to 128 MB before header auth; no total wall-clock read deadline or per-client concurrency limit. | — | — |
| S6 | P0 | `apps/coordinator`, `apps/client`, protocol | CONFIRMED | Request signatures do not include SHA-256 of request body; header `client_id` not bound to body `client_id`. | — | — |
| S7 | P0 | `apps/api/api/security/auth.py`, routers | PARTIAL | `/federations/{id}` scope + UTF-8 byte-compare fixed; per-route service-layer checks & router cleanup remaining. | `fa4db5f` | `.venv/bin/pytest -q tests/unit/test_api_s7_idor.py` |
| S8 | P0 | `apps/coordinator`, `apps/api` | PARTIAL | Removed `"0x_dummy_hash"` fallback; single `ENVIRONMENT` source of truth & startup refusals remaining. | `661c473` | `ruff check .` |
| S9 | P0 | `packages/observability`, `apps/api` | PARTIAL | Bounded `deque(maxlen=1000)` + `# TYPE`/`# HELP` in `metrics.py`; rate-limiter & audit-log updates remaining. | `1603682` | `.venv/bin/pytest -q tests/unit/test_observability_s9.py` |
| S10 | P0 | `apps/coordinator` | PARTIAL | Vectorized NumPy clipping + `coordinate_median`/`trimmed_mean`/`krum` added in `aggregation.py`; held-out eval gate & heartbeat deferral cap remaining. | `908a1eb` | `.venv/bin/pytest -q tests/unit/test_coordinator_s10_robust_agg.py` |
| S11 | P0 | `packages/crypto`, `apps/coordinator`, `apps/client` | PARTIAL | `Signer` + `EncryptedFileSigner` (`0o600`) + rotation runbook added; KMS/Vault backend & prod env-key refusal remaining. | `f233753` | `.venv/bin/pytest -q tests/unit/test_crypto_s11_signer.py` |
| S12 | P0 | `apps/client/network/agent.py` | PARTIAL | Distinguished `coordinator_unreachable` from `federation_complete`; registration deadline, jitter, and subprocess training remaining. | `c78913f` | `ruff check .` |
