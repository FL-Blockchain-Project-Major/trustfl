#!/usr/bin/env bash
set -euo pipefail

ENV_FILE="${TRUSTFL_ENV_FILE:-${HOME}/trustfl-secrets/trustfl.env}"

bash scripts/preflight.sh

if [[ -f "${ENV_FILE}" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
  set +a
fi

export COMPOSE_PROFILES="${COMPOSE_PROFILES:-client-001,client-002,client-003}"
# Startup order: db -> migrate (scripts/migrate.sh / Alembic) -> api -> coordinator.
docker compose up -d --build

echo ""
echo "TrustFL stack started."
echo "  Dashboard:   http://127.0.0.1:3000"
echo "  API:         http://127.0.0.1:8000"
echo "  Coordinator: http://127.0.0.1:8100"
echo "  IPFS GW:     http://127.0.0.1:8081"
echo ""
echo "To stop:       docker compose down"
echo "To wipe state: docker compose down -v"
