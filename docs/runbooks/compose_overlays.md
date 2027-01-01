# TrustFL Compose Overlays Runbook

TrustFL keeps `docker-compose.yml` as the self-contained default development stack (used by `compose-e2e` in CI) and layers production-like features via explicit Compose overlay files listed in `COMPOSE_FILE`.

> **Never track or create `docker-compose.override.yml`.** Docker Compose auto-loads it on every command and silently changes the default stack and CI. The Google OIDC overlay is named `docker-compose.oidc.yml` for this reason.

## Overlay Reference

| File | Purpose | Required variables |
|---|---|---|
| `docker-compose.yml` | Base development stack (Postgres, migrate, Redis, IPFS, Hardhat, contract-deployer, client-init, API, coordinator, clients, dashboard) | None (uses dev defaults) |
| `docker-compose.oidc.yml` | Passes Google OIDC env vars to `api` and `OIDC_LOGIN_URL` to `dashboard` (all default to empty `:-`) | Optional (`OIDC_*`) |
| `docker-compose.zkp.yml` | Mounts pinned ZKP ceremony artifacts read-only and pins `ZKP_VKEY_SHA256` on coordinator & clients | `ZKP_CEREMONY_DIR`, `ZKP_VKEY_SHA256` |
| `docker-compose.public.yml` + `Caddyfile.public` | Caddy HTTP front door behind Tailscale Funnel; fixes subnet and Caddy IP so `api` trusts `X-Forwarded-For` from Caddy only | `PUBLIC_HOSTNAME` (optional overrides: `TRUSTFL_PUBLIC_SUBNET`, `CADDY_PROXY_IP`, `TRUSTED_PROXY_IPS`) |
| `docker-compose.vault.yml` | Persistent single-node HashiCorp Vault 1.18.3 (pinned by digest) for coordinator Ed25519 signing | `COORDINATOR_VAULT_TOKEN` (and external volume `trustfl_vault_data`) |
| `docker-compose.staging.yml` | Sets `ENVIRONMENT=staging` on `api` and `coordinator` only (clients remain `development` because file signer is refused in production-like mode) | None |
| `docker-compose.sepolia.yml` | Points coordinator at Sepolia RPC + manifest and defaults `FL_ROUND_TIMEOUT_SECONDS=300` | `SEPOLIA_RPC_URL`, `COORDINATOR_PRIVATE_KEY` |
| `docker-compose.clients.example.yml` | Mounts separate dataset splits per client at `/data/dataset:ro` | `CLIENT_001_DATASET_DIR`, `CLIENT_002_DATASET_DIR`, `CLIENT_003_DATASET_DIR` |
| `docker-compose.remote-control-plane.yml` | Lets outside machines run clients against the coordinator (set `COORDINATOR_BIND_ADDRESS` to your Tailscale IP only) | `TRUSTFL_ALLOWLIST_FILE`, `TRUSTFL_CLIENT_001_KEY_DIR` |
| `docker-compose.remote-client.yml` | Standalone Compose file for a remote host running a single client | `FL_CLIENT_ID`, `FL_COORDINATOR_URL`, `TRUSTFL_KEYS_DIR`, `ZKP_CEREMONY_DIR`, `FL_DATASET_DIR_HOST` |
| `docker-compose.drill.yml` | **Failure-drill only** — lowers lease TTL to 10s, runs coordinator in `development`, enables `COORDINATOR_STANDBY=true` | None |

## `COMPOSE_FILE` Order

Later files override earlier files. Use this order for the full public staging stack (see `deploy/examples/stack-env.example.sh` and `deploy/examples/public.env.example`):

```bash
export COMPOSE_FILE="docker-compose.yml:docker-compose.oidc.yml:docker-compose.zkp.yml:docker-compose.public.yml:docker-compose.vault.yml:docker-compose.staging.yml"
```

Append `:docker-compose.sepolia.yml` when running against Sepolia instead of the local Hardhat node.

## Three Common Combinations

1. **Local demo (default stack):**
   ```bash
   COMPOSE_PROFILES=client-001,client-002,client-003 docker compose up --build -d
   ```
2. **Staging with Vault and Sepolia:**
   ```bash
   COMPOSE_FILE="docker-compose.yml:docker-compose.vault.yml:docker-compose.staging.yml:docker-compose.sepolia.yml" \
   COMPOSE_PROFILES=client-001,client-002,client-003 \
     docker compose up --build -d
   ```
3. **Public front door (Tailscale Funnel + Caddy + Google OIDC + pinned ZKP + Vault + staging):**
   Copy `deploy/examples/stack-env.example.sh` and `deploy/examples/public.env.example` outside the repo, fill in real values (`chmod 600`), source them, and run `docker compose up --build -d`.

## Restart Rules

- **To restart a single crashed container**, use `docker start <container-name>` or rely on the service's restart policy.
- `docker compose up -d <service>` and `docker compose start <service>` also re-run exited dependencies (such as `contract-deployer`, `migrate`, and `client-init`). Both `contract-deployer` (`scripts/lib/deploymentGuard.js`) and `migrate` (`scripts/migrate.sh`) are now idempotent, but `docker start` avoids unnecessary dependency churn during drills.

## Vault Volume Warning

`docker-compose.vault.yml` declares `trustfl_vault_data` as `external: true` so `docker compose down -v` will not erase Vault storage.

> **WARNING:** Never run `docker volume prune` or `docker system prune --volumes` while `vault-server` is stopped. Docker treats stopped containers' volumes as unused and will permanently delete `trustfl_vault_data`, destroying the Transit signing key and all issued tokens.

Always back up Vault after bootstrapping with `scripts/vault_backup.sh`, keep `vault-init.json` offline, and unseal after restarts with `scripts/vault_unseal.sh`.

## Validation

Run `scripts/validate_compose_overlays.sh` to validate every documented combination (and negative checks) without starting containers.
