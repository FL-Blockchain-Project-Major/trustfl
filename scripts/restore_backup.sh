#!/usr/bin/env bash
set -euo pipefail

BACKUP_FILE="${1:-}"
if [[ -z "$BACKUP_FILE" || ! -f "$BACKUP_FILE" ]]; then
  echo "Usage: $0 <backup.sql>" >&2
  exit 1
fi

: "${DATABASE_URL:?DATABASE_URL must be set}"
psql "$DATABASE_URL" < "$BACKUP_FILE"
echo "OK: restored $BACKUP_FILE"
