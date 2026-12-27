# TrustFL Known Limitations

This document tracks claims, current enforcement status, code evidence, and items that require human action or external infrastructure before production deployment.

| Claim / Area | Status | Evidence | Human Action Required |
|---|---|---|---|
| External smart contract audit (`O2`) | `BLOCKED-ON-HUMAN` | `packages/contracts/`, `docs/runbooks/contract_deployment.md` | External security audit, multisig signer addresses, and Sepolia redeployment (`docs/runbooks/MANUAL_STEPS.md` §4). |
| Groth16 ZKP trusted-setup ceremony (`O4`) | `BLOCKED-ON-HUMAN` | `packages/zkp/`, `docs/proof_statement.md`, `scripts/verify_zkp_ceremony.sh` | Multi-party Powers of Tau + Phase 2 ceremony with independent contributors (`docs/runbooks/MANUAL_STEPS.md` §5). |
| Real HashiCorp Vault provisioning (`S11`) | `BLOCKED-ON-HUMAN` | `packages/crypto/trustfl_crypto/key_signer.py`, `apps/coordinator/network/server.py`, `apps/client/network/agent.py` | Provision real Vault cluster and set `VAULT_ADDR`, `VAULT_TOKEN`, `TRUSTFL_SIGNER_BACKEND=vault` (`docs/runbooks/MANUAL_STEPS.md` §2). |
| Google OIDC Console & secrets (`O9`) | `FIXED` (code) / config human-gated | `apps/api/api/security/oidc_rbac.py`, `docs/runbooks/oidc_google_setup.md` | Register redirect URI and set `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_SESSION_SECRET`, `OIDC_ADMIN_EMAILS`, `OIDC_READ_EMAILS`, plus `OIDC_POST_LOGIN_URL` and `OIDC_LOGIN_URL` for dashboard sign-in (`docs/runbooks/MANUAL_STEPS.md` §1). The session cookie is host-only, so the dashboard and API must share one hostname. |
| Local artifact encryption key (`O7`) | `FIXED` (code) / key human-gated | `packages/storage/trustfl_storage/client.py` | Provision 32-byte base64 key in `TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64` if using local backend in production (`docs/runbooks/MANUAL_STEPS.md` §3). |
| Multi-host WAN & real-cluster failover drills | `BLOCKED-ON-HUMAN` | `tests/chaos/test_chaos_resilience.py` | Run multi-host client session, `kind` staging install, and live two-coordinator SIGKILL failover drill (`docs/runbooks/MANUAL_STEPS.md` §6). |
| Binary NPZ weight transport (`O6`) | `WONTFIX` | Removed in PR-C | JSON transport is the supported path for this release. |
| Dashboard SSE/WebSocket live updates (`O8`) | `WONTFIX` | `apps/dashboard/app/audit/page.tsx` | Polling/SSR pages are supported for this release. |
