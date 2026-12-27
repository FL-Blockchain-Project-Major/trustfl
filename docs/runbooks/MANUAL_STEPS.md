# TrustFL Manual Production Checklist (`BLOCKED-ON-HUMAN`)

These steps require external accounts, credentials, hardware, or human reviewers and cannot be automated inside CI. Never commit secret values to Git.

## 1. Google OIDC Setup (`O9`)
1. In Google Cloud Console (**APIs & Services -> Credentials**), add the exact redirect URI:
   - Local: `http://localhost:8000/auth/oidc/callback`
   - Production: `https://<your-api-domain>/auth/oidc/callback`
2. Set environment variables on the API service:
   - `OIDC_CLIENT_ID`
   - `OIDC_CLIENT_SECRET`
   - `OIDC_REDIRECT_URI`
   - `OIDC_SESSION_SECRET`
   - `OIDC_ADMIN_EMAILS`
   - `OIDC_READ_EMAILS`
3. For sign-in through the dashboard also set `OIDC_POST_LOGIN_URL` (API) and `OIDC_LOGIN_URL` (dashboard); see `docs/runbooks/oidc_google_setup.md` §3.

## 2. HashiCorp Vault Transit Provisioning (`S11`)
1. Provision a production HashiCorp Vault cluster and enable the `transit` secrets engine with Ed25519 keys.
2. Set environment variables on coordinator and client processes:
   - `TRUSTFL_SIGNER_BACKEND=vault`
   - `VAULT_ADDR`
   - `VAULT_TOKEN`
   - `COORDINATOR_VAULT_KEY_NAME`
3. Ensure `TRUSTFL_ALLOW_FILE_KEYS` is unset (or `false`) in production.

## 3. Local Artifact Encryption Key (`O7`)
If using the local storage backend in production, provision a 32-byte base64 key in:
- `TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64`

## 4. Smart Contract Audit & Sepolia Redeploy (`O2`)
1. Commission an external audit of `packages/contracts/`.
2. Provision multisig signer addresses and deploy updated contracts (ABI changed in WP6) following `docs/runbooks/contract_deployment.md`.

## 5. Groth16 ZKP Trusted-Setup Ceremony (`O4`)
Run the multi-party Powers of Tau + Phase 2 ceremony following `docs/runbooks/zkp_trusted_setup_ceremony.md` and pin the resulting `verification_key.json` SHA-256.

## 6. Multi-Host WAN & Real-Cluster Failover Drills
1. Run a multi-host federated training session with independent client hosts.
2. Install the Helm chart into a staging cluster (`kind` or managed Kubernetes) and verify pod readiness, PVC backup CronJob, and restore drill.
3. Run a live two-coordinator SIGKILL failover drill against production-like Postgres.
