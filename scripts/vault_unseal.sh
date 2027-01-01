#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/vault_unseal.sh [--help]

Waits until the Vault container answers `vault status` (exit code != 1),
unseals it using key shares 0 and 1 from VAULT_INIT_FILE via environment
variables (never passing keys on the command line), and prints only the
Initialized and Sealed status lines.

Environment variables:
  VAULT_INIT_FILE   Path to vault operator init JSON (default: $HOME/trustfl-secrets/vault-init.json)
  VAULT_CONTAINER   Container ID/name (default: resolved from `vault-server` service)
EOF
}

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  usage
  exit 0
fi

VAULT_INIT_FILE="${VAULT_INIT_FILE:-${HOME}/trustfl-secrets/vault-init.json}"
if [[ ! -f "${VAULT_INIT_FILE}" ]]; then
  echo "ERROR: VAULT_INIT_FILE not found: ${VAULT_INIT_FILE}" >&2
  exit 1
fi

CONTAINER_ID="${VAULT_CONTAINER:-vault-server}"
if ! docker inspect "${CONTAINER_ID}" >/dev/null 2>&1; then
  resolved="$(docker ps -qf "label=com.docker.compose.service=vault-server" | head -n1 || true)"
  if [[ -n "${resolved}" ]]; then
    CONTAINER_ID="${resolved}"
  fi
fi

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
  echo "ERROR: Vault container ${CONTAINER_ID} did not become reachable." >&2
  exit 1
fi

for idx in 0 1; do
  UNSEAL_KEY="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["unseal_keys_b64"][int(sys.argv[2])])' "${VAULT_INIT_FILE}" "${idx}")"
  UNSEAL_KEY="${UNSEAL_KEY}" docker exec -i -e UNSEAL_KEY "${CONTAINER_ID}" \
    sh -c 'vault operator unseal "$UNSEAL_KEY" >/dev/null'
  unset UNSEAL_KEY
done

set +e
status_out="$(docker exec "${CONTAINER_ID}" vault status 2>&1)"
set -e
printf '%s\n' "${status_out}" | grep -E '^(Initialized|Sealed)[[:space:]]' || true
