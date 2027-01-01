#!/usr/bin/env bash
set -euo pipefail
umask 077

usage() {
  cat <<'EOF'
Usage: scripts/vault_backup.sh [--help]

Archives the persistent Vault Docker volume (default: trustfl_vault_data)
into VAULT_BACKUP_FILE (mode 600).

Note: Vault encrypts its storage using the barrier key. The archive is only
readable with the offline unseal keys from vault-init.json; store those
separately and offline.

Environment variables:
  VAULT_VOLUME       External Docker volume name (default: trustfl_vault_data)
  VAULT_BACKUP_FILE  Output tarball path (default: $HOME/trustfl-secrets/vault-data-<UTC>-backup.tgz)
EOF
}

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  usage
  exit 0
fi

VAULT_VOLUME="${VAULT_VOLUME:-trustfl_vault_data}"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
VAULT_BACKUP_FILE="${VAULT_BACKUP_FILE:-${HOME}/trustfl-secrets/vault-data-${timestamp}-backup.tgz}"

if [[ -e "${VAULT_BACKUP_FILE}" ]]; then
  echo "ERROR: Refusing to overwrite existing backup: ${VAULT_BACKUP_FILE}" >&2
  exit 1
fi

if ! docker volume inspect "${VAULT_VOLUME}" >/dev/null 2>&1; then
  echo "ERROR: Docker volume not found: ${VAULT_VOLUME}" >&2
  exit 1
fi

backup_dir="$(dirname "${VAULT_BACKUP_FILE}")"
backup_name="$(basename "${VAULT_BACKUP_FILE}")"
mkdir -p "${backup_dir}"

docker run --rm \
  -v "${VAULT_VOLUME}:/vault/file:ro" \
  -v "${backup_dir}:/backup" \
  alpine:3.20 \
  tar -czf "/backup/${backup_name}" -C /vault/file .

chmod 600 "${VAULT_BACKUP_FILE}"
echo "Vault backup written to ${VAULT_BACKUP_FILE} (mode 600)."
echo "Reminder: backup is protected by Vault's barrier and requires the offline unseal keys to restore."
