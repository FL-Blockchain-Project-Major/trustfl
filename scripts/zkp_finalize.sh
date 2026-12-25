#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 <contributed.zkey> <verification_key.json>" >&2
  exit 1
fi

INPUT_ZKEY="$1"
OUT_VKEY="$2"
BEACON="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
FINAL_ZKEY="${INPUT_ZKEY%.zkey}.final.zkey"

npx --yes snarkjs zkey beacon "${INPUT_ZKEY}" "${FINAL_ZKEY}" "${BEACON}" 10 -n="TrustFL Final Beacon"
npx --yes snarkjs zkey export verificationkey "${FINAL_ZKEY}" "${OUT_VKEY}"
echo "Verification key SHA-256:"
sha256sum "${OUT_VKEY}"
echo "Pin this digest in your coordinator environment (ZKP_VKEY_SHA256) and run scripts/verify_zkp_ceremony.sh."
