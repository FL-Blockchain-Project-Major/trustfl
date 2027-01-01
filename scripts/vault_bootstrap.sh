#!/usr/bin/env bash
set -euo pipefail
umask 077

usage() {
  cat <<'EOF'
Usage: scripts/vault_bootstrap.sh [--help]

Bootstraps the persistent single-node HashiCorp Vault container from
docker-compose.vault.yml:
  1. Ensures the external volume `trustfl_vault_data` exists.
  2. Starts `vault-server` using a temporary placeholder for
     COORDINATOR_VAULT_TOKEN (required because Compose evaluates `:?`
     across every service even when targeting only vault-server).
  3. Refuses to run if Vault is already initialized or output files exist.
  4. Runs `vault operator init -key-shares=3 -key-threshold=2 -format=json`
     and writes VAULT_INIT_FILE (mode 600).
  5. Unseals via scripts/vault_unseal.sh.
  6. Enables the `transit` engine, creates a non-exportable Ed25519 key
     (VAULT_KEY_NAME), writes a least-privilege policy, and creates an
     orphan periodic token (-period=720h) written to VAULT_TOKEN_FILE (mode 600).

Environment variables:
  VAULT_INIT_FILE       Output init JSON path (default: $HOME/trustfl-secrets/vault-init.json)
  VAULT_TOKEN_FILE      Output token path (default: $HOME/trustfl-secrets/coordinator-vault-token)
  VAULT_CONTAINER       Container name/service (default: vault-server)
  VAULT_KEY_NAME        Transit key & policy name (default: trustfl-coordinator)
  VAULT_VOLUME          External Docker volume name (default: trustfl_vault_data)
  VAULT_COMPOSE_FILES   COMPOSE_FILE list to start vault-server
                        (default: docker-compose.yml:docker-compose.vault.yml)
EOF
}

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  usage
  exit 0
fi

VAULT_INIT_FILE="${VAULT_INIT_FILE:-${HOME}/trustfl-secrets/vault-init.json}"
VAULT_TOKEN_FILE="${VAULT_TOKEN_FILE:-${HOME}/trustfl-secrets/coordinator-vault-token}"
VAULT_SERVICE="${VAULT_SERVICE:-vault-server}"
VAULT_KEY_NAME="${VAULT_KEY_NAME:-trustfl-coordinator}"
VAULT_VOLUME="${VAULT_VOLUME:-trustfl_vault_data}"
VAULT_COMPOSE_FILES="${VAULT_COMPOSE_FILES:-docker-compose.yml:docker-compose.vault.yml}"

if [[ -e "${VAULT_INIT_FILE}" ]]; then
  echo "ERROR: Refusing to overwrite existing ${VAULT_INIT_FILE}" >&2
  exit 1
fi
if [[ -e "${VAULT_TOKEN_FILE}" ]]; then
  echo "ERROR: Refusing to overwrite existing ${VAULT_TOKEN_FILE}" >&2
  exit 1
fi

mkdir -p "$(dirname "${VAULT_INIT_FILE}")" "$(dirname "${VAULT_TOKEN_FILE}")"

if ! docker volume inspect "${VAULT_VOLUME}" >/dev/null 2>&1; then
  docker volume create "${VAULT_VOLUME}" >/dev/null
  echo "Created external Docker volume: ${VAULT_VOLUME}"
fi

# Gotcha: Compose evaluates `:?` on COORDINATOR_VAULT_TOKEN across every service
# even when starting only vault-server. Supply a placeholder for this one call.
COMPOSE_FILE="${VAULT_COMPOSE_FILES}" \
  COORDINATOR_VAULT_TOKEN="bootstrap-placeholder" \
  docker compose up -d "${VAULT_SERVICE}"

CONTAINER_ID="${VAULT_CONTAINER:-$(COMPOSE_FILE="${VAULT_COMPOSE_FILES}" COORDINATOR_VAULT_TOKEN="bootstrap-placeholder" docker compose ps -q "${VAULT_SERVICE}")}"
if [[ -z "${CONTAINER_ID}" ]]; then
  echo "ERROR: Could not locate running container for ${VAULT_SERVICE}" >&2
  exit 1
fi

# Wait until Vault listener is up (status exits 0 unsealed, 2 sealed, 1 error/unreachable).
ready=0
for _ in $(seq 1 30); do
  set +e
  docker exec "${CONTAINER_ID}" vault status >/dev/null 2>&1
  rc=$?
  set -e
  if [[ "${rc}" -ne 1 ]]; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "${ready}" -ne 1 ]]; then
  echo "ERROR: Vault did not become reachable in time." >&2
  exit 1
fi

status_json="$(docker exec "${CONTAINER_ID}" vault status -format=json || true)"
initialized="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("initialized", False))' "${status_json}")"
if [[ "${initialized}" == "True" ]]; then
  echo "ERROR: Vault is already initialized; refusing to re-initialize." >&2
  exit 1
fi

docker exec "${CONTAINER_ID}" vault operator init -key-shares=3 -key-threshold=2 -format=json > "${VAULT_INIT_FILE}"
chmod 600 "${VAULT_INIT_FILE}"
echo "Vault initialized (3 shares, threshold 2); init data written to ${VAULT_INIT_FILE} (mode 600)."

VAULT_INIT_FILE="${VAULT_INIT_FILE}" VAULT_CONTAINER="${CONTAINER_ID}" \
  bash "$(dirname "$0")/vault_unseal.sh"

ROOT_TOKEN="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["root_token"])' "${VAULT_INIT_FILE}")"

VAULT_TOKEN="${ROOT_TOKEN}" docker exec -i -e VAULT_TOKEN "${CONTAINER_ID}" \
  vault secrets enable transit >/dev/null
echo "Enabled Vault transit secrets engine."

VAULT_TOKEN="${ROOT_TOKEN}" docker exec -i -e VAULT_TOKEN "${CONTAINER_ID}" \
  vault write -f "transit/keys/${VAULT_KEY_NAME}" type=ed25519 exportable=false >/dev/null
echo "Created non-exportable Ed25519 transit key: ${VAULT_KEY_NAME}"

POLICY_HCL="$(cat <<EOF
path "transit/sign/${VAULT_KEY_NAME}" {
  capabilities = ["update"]
}
path "transit/keys/${VAULT_KEY_NAME}" {
  capabilities = ["read"]
}
EOF
)"
printf '%s\n' "${POLICY_HCL}" | VAULT_TOKEN="${ROOT_TOKEN}" docker exec -i -e VAULT_TOKEN "${CONTAINER_ID}" \
  vault policy write "${VAULT_KEY_NAME}" - >/dev/null
echo "Wrote least-privilege policy: ${VAULT_KEY_NAME}"

VAULT_TOKEN="${ROOT_TOKEN}" docker exec -i -e VAULT_TOKEN "${CONTAINER_ID}" \
  vault token create -orphan -period=720h -policy="${VAULT_KEY_NAME}" -field=token > "${VAULT_TOKEN_FILE}"
chmod 600 "${VAULT_TOKEN_FILE}"
unset ROOT_TOKEN
echo "Created orphan periodic token (period=720h) and saved to ${VAULT_TOKEN_FILE} (mode 600)."
echo "Bootstrap complete. Back up ${VAULT_VOLUME} with scripts/vault_backup.sh and keep ${VAULT_INIT_FILE} offline."
