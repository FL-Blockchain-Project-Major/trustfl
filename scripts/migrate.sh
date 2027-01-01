#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/migrate.sh [--help]

Runs `alembic -c apps/api/alembic.ini upgrade head` safely and idempotently.

Refuses to silently stamp databases that already contain TrustFL application
tables without an `alembic_version` table (for example, databases created by
development `create_all_tables()`), printing the two safe remedies and exiting
non-zero.

Required environment variables:
  DATABASE_URL   PostgreSQL or SQLite SQLAlchemy connection URL
EOF
}

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  usage
  exit 0
fi

: "${DATABASE_URL:?DATABASE_URL must be set}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ALEMBIC_INI="${ALEMBIC_INI:-${REPO_ROOT}/apps/api/alembic.ini}"

export PYTHONPATH="${REPO_ROOT}:${REPO_ROOT}/packages/observability${PYTHONPATH:+:${PYTHONPATH}}"

python3 - <<'PY'
import os
import sys
from sqlalchemy import create_engine, inspect

url = os.environ["DATABASE_URL"]
if url.startswith("postgresql://"):
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)

app_tables = {
    "federations",
    "clients",
    "rounds",
    "updates",
    "model_artifacts",
    "proofs",
    "blockchain_transactions",
    "blockchain_outbox",
    "coordinator_leases",
    "authorization_nonces",
}

engine = create_engine(url)
try:
    tables = set(inspect(engine).get_table_names())
finally:
    engine.dispose()

existing_app_tables = sorted(tables & app_tables)
if existing_app_tables and "alembic_version" not in tables:
    print(
        "ERROR: Database already contains TrustFL application tables "
        f"({', '.join(existing_app_tables)}) without an 'alembic_version' table.\n"
        "This usually happens when the database was previously initialized by "
        "development create_all_tables(). Refusing to silently stamp or migrate.\n\n"
        "Choose one of these remedies:\n"
        "  1. Wipe and recreate the local database volume:\n"
        "       docker compose down -v\n"
        "  2. If you have verified the existing schema matches HEAD:\n"
        "       alembic -c apps/api/alembic.ini stamp head",
        file=sys.stderr,
    )
    sys.exit(1)
PY

alembic -c "${ALEMBIC_INI}" upgrade head
echo "Database migrations are up to date."
