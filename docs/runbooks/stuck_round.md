# Stuck Round Runbook

## Symptoms
- Round remains in `ACTIVE`, `VALIDATING`, `AGGREGATING`, or `RECOVERY_REQUIRED` beyond `round_timeout_seconds`.
- Coordinator fails fast at startup with `"the chain does not know round N: contracts were redeployed, or the RPC or manifest is wrong"` or `"round N is already Finalized on-chain..."`.

## Diagnosis
1. Check coordinator logs for shape-mismatch quarantine, `Permanent blockchain failure` errors, or startup reconciliation errors (`COORDINATOR_CHAIN_RECONCILE`).
2. Query `/metrics` for `trustfl_coordinator_round_number`, `trustfl_chain_permanent_failures_total`, and pending update count.
3. Run `scripts/drill_chain_snapshot.sh` to compare DB round state against `TrainingRoundRegistry`.

## Fix
1. If a client update is malformed, verify it was quarantined; if coordinator is wedged on a transient error, restart the coordinator (use `docker start` on Compose).
2. If the round is in `RECOVERY_REQUIRED` with `BLOCKCHAIN_PERMANENT_FAILURE`, inspect `blockchain_outbox.last_error` and follow `docs/runbooks/outbox_drain_replay.md`.
3. On Sepolia or slower testnets, ensure `FL_ROUND_TIMEOUT_SECONDS` exceeds confirmation time across all clients (default 300 in `docker-compose.sepolia.yml`).

## Rollback
- Re-open or fail the round via admin API and advance to the next round. Only set `COORDINATOR_CHAIN_RECONCILE=warn` temporarily while diagnosing a mismatch; keep `strict` in production.
