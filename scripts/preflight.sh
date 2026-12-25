#!/usr/bin/env bash
set -euo pipefail

ENV_FILE="${TRUSTFL_ENV_FILE:-${HOME}/trustfl-secrets/trustfl.env}"
ERRORS=0

check_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "FAIL: missing command '$1'. Fix: install $1 and ensure it is on PATH." >&2
    ERRORS=$((ERRORS + 1))
  else
    echo "PASS: found $1 ($("$1" --version 2>/dev/null | head -n1 || echo ok))"
  fi
}

check_cmd docker
if command -v docker >/dev/null 2>&1; then
  if ! docker compose version >/dev/null 2>&1; then
    echo "FAIL: docker compose plugin not available. Fix: install Docker Compose v2." >&2
    ERRORS=$((ERRORS + 1))
  else
    echo "PASS: docker compose available ($(docker compose version --short 2>/dev/null || echo ok))"
  fi
fi

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "FAIL: ${ENV_FILE} not found. Fix: run bash scripts/gen_local_secrets.sh" >&2
  ERRORS=$((ERRORS + 1))
else
  mode="$(stat -c '%a' "${ENV_FILE}" 2>/dev/null || stat -f '%Lp' "${ENV_FILE}" 2>/dev/null || echo unknown)"
  if [[ "${mode}" != "600" ]]; then
    echo "FAIL: ${ENV_FILE} has mode ${mode} (expected 600). Fix: chmod 600 ${ENV_FILE}" >&2
    ERRORS=$((ERRORS + 1))
  else
    echo "PASS: ${ENV_FILE} exists with mode 600"
  fi
fi

pg_port="${POSTGRES_HOST_PORT:-5432}"
for port in 3000 8000 8100 "${pg_port}" 8545 8081; do
  if command -v ss >/dev/null 2>&1 && ss -ltn | awk '{print $4}' | grep -qE "[:.]${port}$"; then
    echo "WARN: port ${port} appears to be in use (for Postgres set POSTGRES_HOST_PORT=5433)." >&2
  fi
done

if command -v free >/dev/null 2>&1; then
  avail_mb="$(free -m | awk '/^Mem:/ {print $7}')"
  if [[ -n "${avail_mb}" && "${avail_mb}" -lt 6144 ]]; then
    echo "WARN: available RAM is ${avail_mb} MiB (< 6144 MiB). Consider running fewer clients." >&2
  else
    echo "PASS: available RAM ${avail_mb:-unknown} MiB"
  fi
fi

if [[ "${ENVIRONMENT:-development}" == "production" && -f "${ENV_FILE}" ]]; then
  if grep -qE '=(ci-|trustfl-.*-dev|dev-only-)' "${ENV_FILE}"; then
    echo "FAIL: test/dev keys found in ${ENV_FILE} with ENVIRONMENT=production. Fix: re-run scripts/gen_local_secrets.sh --force" >&2
    ERRORS=$((ERRORS + 1))
  fi
fi

if [[ "${ERRORS}" -ne 0 ]]; then
  echo "Preflight failed with ${ERRORS} error(s)." >&2
  exit 1
fi
echo "Preflight PASSED."
