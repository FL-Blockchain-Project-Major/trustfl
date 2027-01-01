# TrustFL Manual Production & Acceptance Checklist

These steps track human-gated accounts, hardware, and real-environment runs performed outside CI. Never commit secret values to Git.

See also: [Compose Overlays Runbook](compose_overlays.md), [Coordinator Recovery Drill](../evidence/coordinator-recovery-drill.md), and [Sepolia Golden Run](../evidence/sepolia-golden-run.md).

## 1. Google OIDC Setup (`O9`) — Completed by Owner
1. In Google Cloud Console (**APIs & Services -> Credentials**), register redirect URI:
   - Local: `http://localhost:8000/auth/oidc/callback`
   - Public Funnel: `https://<PUBLIC_HOSTNAME>/auth/oidc/callback`
2. Configure `docker-compose.oidc.yml` (renamed from `docker-compose.override.yml`) via an env file based on `deploy/examples/public.env.example`:
   - `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`, `OIDC_SESSION_SECRET`, `OIDC_ADMIN_EMAILS`, `OIDC_READ_EMAILS`
   - `OIDC_POST_LOGIN_URL` (API) and `OIDC_LOGIN_URL` (dashboard); see `docs/runbooks/oidc_google_setup.md` §3.

## 2. Public Front Door (Tailscale Funnel + Caddy) — Completed by Owner
1. Enable `docker-compose.public.yml` with `Caddyfile.public` and set `PUBLIC_HOSTNAME`.
2. Caddy routes only `/auth/oidc/login` and `/auth/oidc/callback` to `api:8000` and everything else to `dashboard:3000`, on a fixed Compose subnet so `api` sets `TRUSTED_PROXY_IPS` strictly to the Caddy container IP.

## 3. HashiCorp Vault Transit Provisioning (`S11`) — Single-Node Completed by Owner
1. Create the persistent external volume once (`docker volume create trustfl_vault_data`) and run `scripts/vault_bootstrap.sh` with `docker-compose.vault.yml`.
2. After container restarts, unseal with `scripts/vault_unseal.sh`.
3. Back up Vault storage with `scripts/vault_backup.sh` and keep `vault-init.json` offline.
4. Set `TRUSTFL_SIGNER_BACKEND=vault`, `VAULT_ADDR`, `COORDINATOR_VAULT_TOKEN`, `COORDINATOR_VAULT_KEY_NAME`. Never run `docker volume prune` while `vault-server` is stopped.
5. Production HA/TLS Vault with split-custody unseal keys remains pending (see `docs/runbooks/vault_production.md`).

## 4. Database Migrations & Backups / Restore Test — Completed by Owner
1. Staging/production Compose runs `scripts/migrate.sh` automatically via the `migrate` service (`db -> migrate -> api -> coordinator`).
2. Run encrypted backups with `scripts/backup_postgres.sh` (checks `pg_dump` vs PostgreSQL server major version) and test restores with `scripts/restore_postgres.sh`.
3. If using the local artifact backend in production, provision `TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64`.

## 5. Smart Contract Deployment (Sepolia) & Audit (`O2`) — Sepolia Completed; Audit Pending
1. Sepolia contracts deployed and verified (`scripts/deploy_sepolia.sh`, `docs/evidence/sepolia-golden-run.md`).
2. Contract deployment (`deploy.js` under `packages/contracts`) is now idempotent via `deploymentGuard.js` (`FORCE_REDEPLOY=true` overrides).
3. External smart contract audit and multisig `DEFAULT_ADMIN_ROLE` handover remain `BLOCKED-ON-HUMAN` (`docs/runbooks/contract_deployment.md`).

## 6. Groth16 ZKP Trusted-Setup Ceremony (`O4`) — Single Contributor Completed; Multi-Party Pending
1. Single contributor + beacon ceremony completed and pinned via `docker-compose.zkp.yml` (`ZKP_CEREMONY_DIR`, `ZKP_VKEY_SHA256`, `scripts/verify_zkp_ceremony.sh`).
2. Collecting friends' independent contributions remains `BLOCKED-ON-HUMAN` (`docs/runbooks/zkp_trusted_setup_ceremony.md`).

## 7. Drills & Golden Run
1. **Coordinator crash-and-recover drill (local):** completed (`docs/evidence/coordinator-recovery-drill.md`); snapshot helper: `scripts/drill_chain_snapshot.sh`.
2. **Sepolia golden run (staging + Vault + pinned ZKP + 3 local clients):** passed for rounds 1–3 (`docs/evidence/sepolia-golden-run.md`), verified with `scripts/verify_round.py` and `scripts/manual_smoke_test.sh`.
3. **Validate Compose overlays without starting containers:** `scripts/validate_compose_overlays.sh`.
4. **Client identity generation & allowlist merging (for multi-host):** `scripts/generate_client_identity.sh` and `scripts/build_allowlist.py`.
5. **Remaining `BLOCKED-ON-HUMAN`:** multi-host run with friends (`docker-compose.remote-control-plane.yml`, `docker-compose.remote-client.yml`), live Kubernetes Helm install/backup/restore drill, and re-running the coordinator outage drill with WS4 clients.
