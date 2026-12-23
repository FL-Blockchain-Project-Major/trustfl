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
