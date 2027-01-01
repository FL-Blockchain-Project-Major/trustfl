#!/usr/bin/env bash
set -euo pipefail

API_URL="${API_URL:-http://127.0.0.1:8000}"
coord_host="${COORDINATOR_BIND_ADDRESS:-127.0.0.1}"
if [[ -z "${coord_host}" || "${coord_host}" == "0.0.0.0" || "${coord_host}" == "::" ]]; then
  coord_host="127.0.0.1"
fi
if [[ "${coord_host}" == *:* && "${coord_host}" != \[*\] ]]; then
  coord_host="[${coord_host}]"
fi
COORD_URL="${COORD_URL:-http://${coord_host}:${COORDINATOR_HOST_PORT:-8100}}"
DASH_URL="${DASH_URL:-http://127.0.0.1:3000}"
IPFS_GATEWAY="${IPFS_GATEWAY:-http://127.0.0.1:8081/ipfs}"
NUM_ROUNDS="${FL_NUM_ROUNDS:-3}"
FAILURES=0

pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1" >&2; FAILURES=$((FAILURES + 1)); }

auth_args=()
if [[ -n "${API_READ_KEY:-}" ]]; then
  auth_args=(-H "Authorization: Bearer ${API_READ_KEY}")
fi

if curl -fsS "${auth_args[@]}" "${API_URL}/health" >/dev/null; then
  pass "API /health"
else
  fail "API /health (${API_URL}/health)"
fi

if curl -fsS "${COORD_URL}/health" >/dev/null; then
  pass "Coordinator /health"
else
  fail "Coordinator /health (${COORD_URL}/health)"
fi

code="$(curl -s -o /dev/null -w '%{http_code}' "${API_URL}/federations" || echo 000)"
if [[ "${code}" == "401" ]]; then
  pass "Unauthenticated /federations returns 401"
else
  fail "Expected 401 for unauthenticated /federations, got ${code}"
fi

if [[ -n "${API_READ_KEY:-}" ]]; then
  code="$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Authorization: Bearer ${API_READ_KEY}" "${API_URL}/blockchain/transactions/1/retry" || echo 000)"
  if [[ "${code}" == "401" || "${code}" == "403" ]]; then
    pass "Read key cannot access admin retry endpoint (HTTP ${code})"
  else
    fail "Expected 401/403 for read key on admin endpoint, got ${code}"
  fi
fi

if command -v python3 >/dev/null 2>&1 && [[ -f scripts/verify_round.py ]]; then
  for r in $(seq 1 "${NUM_ROUNDS}"); do
    if python3 scripts/verify_round.py --api-url "${API_URL}" --round-id "${r}" --ipfs-gateway "${IPFS_GATEWAY}" --require-coordinator-signature >/dev/null 2>&1; then
      pass "verify_round.py round ${r} (signature + Merkle)"
    else
      fail "verify_round.py round ${r} failed"
    fi
  done
fi

if [[ "${FAILURES}" -ne 0 ]]; then
  echo "Smoke test finished with ${FAILURES} failure(s)." >&2
  exit 1
fi
echo "Smoke test PASSED."
