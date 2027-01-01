#!/usr/bin/env bash
set -euo pipefail

# Validate all tracked Docker Compose overlay combinations without starting
# containers. Requires Docker Compose v2 (`docker compose`).

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "${REPO_ROOT}"

# 1. No tracked file may be named docker-compose.override.yml (Compose auto-loads it).
if git ls-files --error-unmatch docker-compose.override.yml >/dev/null 2>&1; then
  echo "FAIL: docker-compose.override.yml must never be tracked in git." >&2
  exit 1
fi
echo "PASS: docker-compose.override.yml is not tracked."

# Dummy values strictly for Compose config interpolation checks.
DUMMY_KEY="0x1111111111111111111111111111111111111111111111111111111111111111"
DUMMY_RPC="https://sepolia.example.invalid/v2/dummy-placeholder"
DUMMY_VKEY_SHA="0000000000000000000000000000000000000000000000000000000000000000"
DUMMY_TOKEN="dummy-vault-token-placeholder"
DUMMY_DIR="/tmp/trustfl-overlay-validate"
mkdir -p "${DUMMY_DIR}/client_001"
printf '{}\n' > "${DUMMY_DIR}/allowlist.json"
trap 'rm -rf "${DUMMY_DIR}"' EXIT

check_no_secrets() {
  local label="$1"
  local content="$2"
  local allow_hardhat_key="${3:-true}"
  if printf '%s' "${content}" | grep -qE 'hvs\.|BEGIN [A-Z ]*PRIVATE KEY|alchemy\.com/v2/|GOCSPX'; then
    echo "FAIL: literal secret pattern detected in resolved config (${label})" >&2
    exit 1
  fi
  if [[ "${allow_hardhat_key}" == "false" ]]; then
    if printf '%s' "${content}" | grep -qE '0x[0-9a-fA-F]{64}'; then
      echo "FAIL: literal 64-hex key detected in resolved config (${label})" >&2
      exit 1
    fi
  fi
}

validate_combo() {
  local label="$1"
  shift
  local rendered
  rendered="$(docker compose --env-file /dev/null "$@" config)"
  check_no_secrets "${label}" "${rendered}" "true"
  echo "PASS: ${label}"
}

# 2. Base file alone
validate_combo "base (docker-compose.yml)" -f docker-compose.yml

# 3. Documented overlay combinations
env \
  COORDINATOR_VAULT_TOKEN="${DUMMY_TOKEN}" \
  ZKP_CEREMONY_DIR="${DUMMY_DIR}" \
  ZKP_VKEY_SHA256="${DUMMY_VKEY_SHA}" \
  PUBLIC_HOSTNAME="trustfl.example.invalid" \
  docker compose --env-file /dev/null \
    -f docker-compose.yml \
    -f docker-compose.oidc.yml \
    -f docker-compose.zkp.yml \
    -f docker-compose.public.yml \
    -f docker-compose.vault.yml \
    -f docker-compose.staging.yml \
    config > "${DUMMY_DIR}/public-stack.yml"
check_no_secrets "public+oidc+zkp+vault+staging" "$(cat "${DUMMY_DIR}/public-stack.yml")" "true"
grep -q "TRUSTED_PROXY_IPS: 172.28.0.10" "${DUMMY_DIR}/public-stack.yml" || {
  echo "FAIL: public overlay did not set TRUSTED_PROXY_IPS to Caddy IP" >&2
  exit 1
}
echo "PASS: public+oidc+zkp+vault+staging (including TRUSTED_PROXY_IPS)"

env \
  COORDINATOR_VAULT_TOKEN="${DUMMY_TOKEN}" \
  SEPOLIA_RPC_URL="${DUMMY_RPC}" \
  COORDINATOR_PRIVATE_KEY="${DUMMY_KEY}" \
  docker compose --env-file /dev/null \
    -f docker-compose.yml \
    -f docker-compose.vault.yml \
    -f docker-compose.staging.yml \
    -f docker-compose.sepolia.yml \
    config -q
echo "PASS: vault+staging+sepolia"

validate_combo "drill" -f docker-compose.yml -f docker-compose.drill.yml

env \
  TRUSTFL_ALLOWLIST_FILE="${DUMMY_DIR}/allowlist.json" \
  TRUSTFL_CLIENT_001_KEY_DIR="${DUMMY_DIR}/client_001" \
  docker compose --env-file /dev/null \
    -f docker-compose.yml \
    -f docker-compose.remote-control-plane.yml \
    config -q
echo "PASS: remote-control-plane"

env \
  FL_CLIENT_ID="client_002" \
  FL_COORDINATOR_URL="http://100.64.0.1:8100" \
  TRUSTFL_KEYS_DIR="${DUMMY_DIR}" \
  ZKP_CEREMONY_DIR="${DUMMY_DIR}" \
  FL_DATASET_DIR_HOST="${DUMMY_DIR}" \
  docker compose --env-file /dev/null \
    -f docker-compose.remote-client.yml \
    config -q
echo "PASS: remote-client"

# 4. Clients split overlay
env \
  CLIENT_001_DATASET_DIR="${DUMMY_DIR}" \
  CLIENT_002_DATASET_DIR="${DUMMY_DIR}" \
  CLIENT_003_DATASET_DIR="${DUMMY_DIR}" \
  docker compose --env-file /dev/null \
    --profile client-001 --profile client-002 --profile client-003 \
    -f docker-compose.yml \
    -f docker-compose.clients.example.yml \
    config > "${DUMMY_DIR}/clients.yml"
grep -q "target: /data/dataset" "${DUMMY_DIR}/clients.yml" || {
  echo "FAIL: docker-compose.clients.example.yml does not mount /data/dataset" >&2
  exit 1
}
echo "PASS: clients.example (mounts /data/dataset)"

# 5. Negative test: sepolia overlay MUST fail when required variables are unset.
if env -u SEPOLIA_RPC_URL -u COORDINATOR_PRIVATE_KEY \
  docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.sepolia.yml config -q >/dev/null 2>&1; then
  echo "FAIL: sepolia overlay succeeded without SEPOLIA_RPC_URL / COORDINATOR_PRIVATE_KEY" >&2
  exit 1
fi
echo "PASS: sepolia overlay fails closed without required variables"

echo "All Compose overlay checks PASSED."
