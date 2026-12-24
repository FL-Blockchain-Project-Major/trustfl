# TrustFL Known Limitations

This document tracks claims, current enforcement status, code evidence, and items that require human action or external infrastructure before production deployment.

| Claim / Area | Status | Evidence | Human Action Required |
|---|---|---|---|
| External smart contract audit (`O2`) | `BLOCKED-ON-HUMAN` | `packages/contracts/`, `docs/runbooks/contract_deployment.md` | External security audit, multisig signer addresses, and Sepolia redeployment (ABI changed in WP6). |
| Groth16 ZKP trusted-setup ceremony (`O4`) | `BLOCKED-ON-HUMAN` | `packages/zkp/`, `docs/proof_statement.md`, `docs/runbooks/zkp_trusted_setup_ceremony.md` | Multi-party Powers of Tau + Phase 2 ceremony with independent contributors; setup is development-grade until run. |
| Vault Transit signing backend (`S11`) | `PARTIAL` / `BLOCKED-ON-HUMAN` | `packages/crypto/trustfl_crypto/key_signer.py`, `apps/client/network/agent.py` | Provision real HashiCorp Vault and set `VAULT_ADDR` / `VAULT_TOKEN` / `TRUSTFL_SIGNER_BACKEND=vault`. |
| Google OIDC login (`O9`) | `FIXED` (code) / config human-gated | `apps/api/api/security/oidc_rbac.py`, `docs/runbooks/oidc_google_setup.md` | Register redirect URI in Google Console and set `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_SESSION_SECRET`, `OIDC_ADMIN_EMAILS`, `OIDC_READ_EMAILS`. |
| Multi-host WAN & real-cluster failover drills | `BLOCKED-ON-HUMAN` | `tests/chaos/test_chaos_resilience.py` | Run multi-host client run, `kind` staging install, and live two-coordinator SIGKILL failover drill. |
| Binary NPZ weight transport (`O6`) | `OPEN` | Removed in PR-C | Not implemented; JSON transport is used today. |
| Tx EIP-1559 fee estimator & reorg detection (`O3`) | `PARTIAL` | `packages/blockchain/trustfl_blockchain/tx_policy.py` | Only gas buffer and revert handling are wired into the send path today. |
| Client registration deadline, jitter, subprocess cleanup (`S12`) | `PARTIAL` | `apps/client/network/agent.py` | Follow-up work remaining. |
| `promtool` CI rule verification (`S9`) | `PARTIAL` | `deploy/helm/trustfl/templates/prometheusrule.yaml` | Add checksum-pinned `promtool` check/test step in CI. |
| Dashboard SSE/WebSocket & multi-federation UI (`O8`) | `PARTIAL` | `apps/dashboard/app/audit/page.tsx` | Follow-up UI work remaining. |
