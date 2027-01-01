#!/usr/bin/env bash
set -euo pipefail
umask 077

usage() {
  cat <<'EOF'
Usage: scripts/generate_client_identity.sh --client-id <id> --keys-dir <dir> [--image <image>]

Generates an Ed25519 identity inside the TrustFL client container image using
ClientIdentity.generate, writes <keys-dir>/<client-id>/private.pem (mode 600),
refuses to overwrite an existing key, and prints only the public allowlist JSON
line: {"<client_id>": "<public_key_b64>"}.
EOF
}

CLIENT_ID=""
KEYS_DIR=""
CLIENT_IMAGE="${TRUSTFL_CLIENT_IMAGE:-trustfl-client:local}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h)
      usage
      exit 0
      ;;
    --client-id)
      CLIENT_ID="${2:?--client-id requires a value}"
      shift 2
      ;;
    --keys-dir)
      KEYS_DIR="${2:?--keys-dir requires a value}"
      shift 2
      ;;
    --image)
      CLIENT_IMAGE="${2:?--image requires a value}"
      shift 2
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [[ -z "${CLIENT_ID}" || -z "${KEYS_DIR}" ]]; then
  echo "ERROR: --client-id and --keys-dir are required." >&2
  usage >&2
  exit 1
fi

target_dir="${KEYS_DIR}/${CLIENT_ID}"
target_key="${target_dir}/private.pem"
if [[ -e "${target_key}" ]]; then
  echo "ERROR: Refusing to overwrite existing identity key: ${target_key}" >&2
  exit 1
fi

mkdir -p "${target_dir}"
chmod 700 "${target_dir}"

docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "${target_dir}:/out" \
  -e CLIENT_ID="${CLIENT_ID}" \
  "${CLIENT_IMAGE}" \
  python -c '
import json, os
from pathlib import Path
from trustfl_crypto.keys import ClientIdentity

cid = os.environ["CLIENT_ID"]
out_path = Path("/out/private.pem")
if out_path.exists():
    raise SystemExit("Refusing to overwrite existing private.pem")
identity = ClientIdentity.generate(cid)
identity.save(out_path)
os.chmod(out_path, 0o600)
print(json.dumps({cid: identity.public_key_b64}))
'

chmod 600 "${target_key}"
