# HashiCorp Vault Production Runbook (Transit Engine)

## Overview
In production, TrustFL uses HashiCorp Vault's `transit` secrets engine via `VaultTransitSigner` (`packages/crypto/trustfl_crypto/key_signer.py`). The `vault` service in `docker-compose.yml` (`profiles: ["vault"]`) runs Vault in dev mode for local testing only; do **not** use dev mode in production.

## Production Setup
1. **Storage**: Configure Raft integrated storage (`storage "raft"`) or Consul on persistent encrypted volumes.
2. **Initialize**:
   ```bash
   vault operator init -key-shares=5 -key-threshold=3
   ```
   Store the unseal keys and root token in separate offline/HSM vaults.
3. **Unseal**:
   ```bash
   vault operator unseal <key_1>
   vault operator unseal <key_2>
   vault operator unseal <key_3>
   ```
4. **Enable Transit & Create Ed25519 Key**:
   ```bash
   vault secrets enable transit
   vault write -f transit/keys/trustfl-coordinator type=ed25519
   ```
5. **Configure TrustFL**:
   Set `TRUSTFL_SIGNER_BACKEND=vault`, `VAULT_ADDR`, and a least-privilege `VAULT_TOKEN` (scoped to `transit/sign/trustfl-coordinator` and `transit/keys/trustfl-coordinator`).

## Persistent Single-Node Compose Re-Bootstrap & Volume-Loss Lesson

### Incident Lesson
During manual staging testing, the external Docker volume `trustfl_vault_data` was accidentally deleted (for example via volume pruning while `vault-server` was stopped). That permanently destroyed the Transit signing key and every issued Vault token, forcing a full manual re-bootstrap (init, unseal, enable `transit`, create key, policy, periodic orphan token).

> **WARNING:** Never run `docker volume prune` or `docker system prune --volumes` while `vault-server` is stopped.

### Automated Scripts
- **Bootstrap / re-bootstrap (fresh volume only; refuses if already initialized or output files exist):**
  ```bash
  bash scripts/vault_bootstrap.sh
  ```
  Automatically handles the Compose `:?` interpolation gotcha by passing `COORDINATOR_VAULT_TOKEN=bootstrap-placeholder` when starting `vault-server` alone, initializes with `-key-shares=3 -key-threshold=2`, unseals, enables `transit`, creates a non-exportable Ed25519 key `trustfl-coordinator`, writes the least-privilege policy, and saves a 720h periodic orphan token to `VAULT_TOKEN_FILE` (mode `600`).
- **Unseal after container restart:**
  ```bash
  bash scripts/vault_unseal.sh
  ```
  Reads unseal shares 0 and 1 from `VAULT_INIT_FILE` and passes them via `docker exec -i -e UNSEAL_KEY` so keys never appear on a command line.
- **Back up the Vault data volume:**
  ```bash
  bash scripts/vault_backup.sh
  ```
  Archives `trustfl_vault_data` into a mode-`600` tarball (`VAULT_BACKUP_FILE`). The archive is protected by Vault's encryption barrier and can only be read with the offline unseal keys from `vault-init.json`; store unseal keys separately and offline.
