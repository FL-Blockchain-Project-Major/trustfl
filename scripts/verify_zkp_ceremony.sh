#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 3 ]; then
  echo "Usage: $0 <r1cs_file> <ptau_file> <final_zkey_file>" >&2
  exit 2
fi

R1CS="$1"
PTAU="$2"
ZKEY="$3"

npx snarkjs zkey verify "$R1CS" "$PTAU" "$ZKEY"
echo "Final zkey SHA-256:"
sha256sum "$ZKEY"
