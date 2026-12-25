# TrustFL Manual Testing Runbook

Follow these steps in order from a fresh clone of the repository.

## 1. Prerequisites
- Docker Engine and Docker Compose v2 (`docker compose version`).
- Python 3.11+ and OpenSSL.
- At least 6 GB free RAM for the 3-client stack (use fewer clients in `COMPOSE_PROFILES` if lower).
- Note: if port `5432` is already in use on your host, export `POSTGRES_HOST_PORT=5433` before starting.

## 2. Generate Local Secrets
```bash
bash scripts/gen_local_secrets.sh
```
Expected: creates `~/trustfl-secrets/trustfl.env` (mode `600`) and `~/trustfl-secrets/backup.key` (mode `600`) without printing any secret value.

## 3. Run Preflight Checks
```bash
bash scripts/preflight.sh
```
Expected: `Preflight PASSED.` Fix any `FAIL` line printed before continuing.

## 4. Start the Local Stack
```bash
bash scripts/up.sh
```
Notes:
- The coordinator exits by design after completing `FL_NUM_ROUNDS` (default `3`). Set `FL_NUM_ROUNDS=<n>` to run more rounds.
- To stop: `docker compose down`
- To wipe all state and start fresh: `docker compose down -v`

## 5. Run the Smoke Test
```bash
set -a && source ~/trustfl-secrets/trustfl.env && set +a
bash scripts/manual_smoke_test.sh
```
Expected: `PASS` lines for API `/health`, Coordinator `/health`, auth checks (401/403), and `verify_round.py --require-coordinator-signature`.

## 6. Google OIDC Setup (`O9`)
See `docs/runbooks/MANUAL_STEPS.md` §1 for the redirect URI and required env vars (`OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`, `OIDC_SESSION_SECRET`, `OIDC_ADMIN_EMAILS`, `OIDC_READ_EMAILS`).

## 7. HashiCorp Vault Transit Provisioning (`S11`)
See `docs/runbooks/MANUAL_STEPS.md` §2 and `docs/runbooks/vault_production.md`.

## 8. Sepolia Contract Deploy (`O2`)
Set `SEPOLIA_RPC_URL` and `DEPLOYER_PRIVATE_KEY`, then deploy using `packages/contracts/hardhat.config.*` and `docs/runbooks/contract_deployment.md`. Point the coordinator at the deployed manifest using `BLOCKCHAIN_RPC_URL`, `BLOCKCHAIN_CONTRACTS_JSON`, and `COORDINATOR_PRIVATE_KEY`.

## 9. Groth16 ZKP Trusted-Setup Ceremony (`O4`)
Follow `docs/runbooks/zkp_trusted_setup_ceremony.md` and verify with `bash scripts/verify_zkp_ceremony.sh`.

## 10. Backup & Restore Drill
Use `scripts/backup_postgres.sh`, `scripts/verify_backup.sh`, and `scripts/restore_postgres.sh` with `BACKUP_ENCRYPTION_KEY_FILE` from step 2.

## 11. Multi-Host / `kind` Staging & Failover Drills
See `docs/runbooks/MANUAL_STEPS.md` §6 and `docs/runbooks/coordinator_failover.md`.
