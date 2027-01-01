#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/drill_chain_snapshot.sh [--out <file>] [--help]

Captures a point-in-time snapshot comparing on-chain TrainingRoundRegistry
state (block number and status of rounds 1..3) with PostgreSQL state (rounds,
updates, coordinator lease fencing token, and blockchain_outbox).

Uses `docker compose run --rm --no-deps coordinator python` with web3 for chain
reads and `docker compose exec -T db psql` for database reads. If --out is
provided, appends the snapshot to that file as well as printing to stdout.
EOF
}

OUT_FILE=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h)
      usage
      exit 0
      ;;
    --out)
      OUT_FILE="${2:?--out requires a file path}"
      shift 2
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

capture() {
  echo "=== TrustFL Chain & DB Snapshot ($(date -u +%Y-%m-%dT%H:%M:%SZ)) ==="
  echo "--- On-chain (TrainingRoundRegistry rounds 1..3) ---"
  docker compose run --rm --no-deps coordinator python - <<'PY' || echo "WARN: chain snapshot failed"
import json, os
from web3 import Web3

rpc_url = os.environ["BLOCKCHAIN_RPC_URL"]
manifest_path = os.environ["BLOCKCHAIN_CONTRACTS_JSON"]
with open(manifest_path, encoding="utf-8") as fh:
    contracts = json.load(fh)["contracts"]

w3 = Web3(Web3.HTTPProvider(rpc_url))
print(f"block_number={w3.eth.block_number}")
registry_info = contracts["TrainingRoundRegistry"]
print(f"TrainingRoundRegistry={registry_info['address']}")
reg = w3.eth.contract(address=registry_info["address"], abi=registry_info["abi"])
labels = {0: "None", 1: "Created", 2: "Active", 3: "Finalized"}
for r in (1, 2, 3):
    info = reg.functions.getRound(r).call()
    status = int(info[3])
    print(f"round_{r}={labels.get(status, f'Unknown({status})')}")
PY

  echo "--- Database ---"
  docker compose exec -T db sh -c 'psql -U "${POSTGRES_USER:-trustfl}" -d "${POSTGRES_DB:-trustfl}" -P pager=off -c "SELECT federation_id, holder_id, fencing_token, expires_at FROM coordinator_leases;" -c "SELECT id, round_number, status, model_version FROM rounds ORDER BY round_number;" -c "SELECT id, round_id, client_id, status FROM updates ORDER BY round_id, client_id;" -c "SELECT id, event_type, status, attempts, LEFT(COALESCE(last_error, '\'''\''), 80) AS last_error FROM blockchain_outbox ORDER BY created_at;"' || echo "WARN: db snapshot failed"
  echo ""
}

if [[ -n "${OUT_FILE}" ]]; then
  mkdir -p "$(dirname "${OUT_FILE}")"
  capture | tee -a "${OUT_FILE}"
else
  capture
fi
