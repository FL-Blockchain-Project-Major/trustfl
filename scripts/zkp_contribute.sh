#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 <input.zkey> <output.zkey>" >&2
  exit 1
fi

INPUT_ZKEY="$1"
OUTPUT_ZKEY="$2"
ENTROPY="$(head -c 64 /dev/urandom | od -An -tx1 | tr -d ' \n')"

npx --yes snarkjs zkey contribute "${INPUT_ZKEY}" "${OUTPUT_ZKEY}" \
  --name="TrustFL contributor $(date -u +%Y%m%dT%H%M%SZ)" \
  -e="${ENTROPY}"
