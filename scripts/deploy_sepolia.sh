#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${SEPOLIA_RPC_URL:-}" || -z "${DEPLOYER_PRIVATE_KEY:-}" ]]; then
  echo "ERROR: SEPOLIA_RPC_URL and DEPLOYER_PRIVATE_KEY must be set." >&2
  exit 1
fi

cd packages/contracts
if [[ "${1:-}" == "--dry-run" ]]; then
  echo "Dry-run: compiling contracts and verifying Sepolia config..."
  npx hardhat compile
  echo "Dry-run complete. Re-run without --dry-run to deploy."
  exit 0
fi

npx hardhat compile
npx hardhat run scripts/deploy.js --network sepolia
