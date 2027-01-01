#!/usr/bin/env bash
set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL is required}"
: "${BACKUP_ENCRYPTION_KEY_FILE:?BACKUP_ENCRYPTION_KEY_FILE must point to a secret-manager-provided key file}"

archive="${1:?usage: restore_postgres.sh BACKUP_FILE}"
manifest="$archive.sha256"
[[ -f "$archive" && -f "$manifest" ]] || { echo "Backup or checksum missing" >&2; exit 1; }
sha256sum --check "$manifest"
tmp="$(mktemp "${TMPDIR:-/tmp}/trustfl-restore.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
python3 "$(dirname "$0")/backup_crypto.py" decrypt "$archive" "$tmp" \
  --key-file "$BACKUP_ENCRYPTION_KEY_FILE"

pg_restore_major="$(pg_restore --version 2>/dev/null | grep -oE '[0-9]+' | head -n1 || true)"
server_major=""
if command -v psql >/dev/null 2>&1; then
  server_major="$(psql "$DATABASE_URL" -Atc "SHOW server_version;" 2>/dev/null | grep -oE '^[0-9]+' || true)"
fi
if [[ -n "$pg_restore_major" && -n "$server_major" ]] && (( pg_restore_major > server_major )); then
  echo "WARN: pg_restore major version (${pg_restore_major}) is newer than PostgreSQL server (${server_major}); if restore fails on transaction_timeout, recreate the backup with a v${server_major} pg_dump." >&2
fi

pg_restore --exit-on-error --clean --if-exists --no-owner --no-acl --dbname="$DATABASE_URL" "$tmp"
echo "Restore completed; run reconciliation before enabling coordinators."
