# Outbox Drain and Replay Runbook

## Symptoms
- `blockchain_outbox` table has growing `PENDING`, `RETRY`, or `FAILED` entries for on-chain transactions.
- Alert `TrustFLChainPermanentFailure` fires (`trustfl_chain_permanent_failures_total{function=...}` incremented).

## Failure States (Waiting vs. Given Up)
- **`RETRY` (waiting for the chain):** Transient error (connection error, timeout, `nonce too low`, `replacement transaction underpriced`, 5xx/429, reorg). Retried automatically with bounded backoff.
- **`FAILED` (given up):** Either the transient retry budget was exhausted OR a permanent contract revert (`execution reverted`, `reverted with reason string`, `stale or invalid round`) occurred twice (initial + 1 retry). Automatic retries stop immediately and `last_error` stores the revert text.
  - For `UPDATE_SUBMISSION` permanent failure: the update row remains `SUBMITTED` (not falsely `VERIFIED` or `REJECTED`) while its outbox row is `FAILED`, distinguishing it from a transient rollback or `RETRY`.
  - For `UPDATE_VERIFICATION` permanent failure: the update remains `SUBMITTED` and `outbox_proof_<id>` is `FAILED`.
  - For `ROUND_COMMIT` / `recordAggregation` permanent failure: the round transitions to `RECOVERY_REQUIRED` with `reason="BLOCKCHAIN_PERMANENT_FAILURE"` and the outbox event is `FAILED`.

## Diagnosis
1. Inspect `blockchain_outbox` rows with `status IN ('PENDING', 'RETRY', 'FAILED')` and inspect `last_error`.
2. Confirm RPC connectivity and compare DB round numbers with `TrainingRoundRegistry` (`scripts/drill_chain_snapshot.sh`).
3. If the coordinator exited at startup with `"the chain does not know round N"`, the chain was reset or the RPC/manifest points to the wrong deployment.

## Fix
1. Fix the root cause (restore RPC health, point `BLOCKCHAIN_CONTRACTS_JSON` at the right deployment, or resolve the stale round state).
2. Re-queue only after verifying the root cause is fixed: reset the intended `FAILED` rows to `PENDING` (or use `POST /blockchain/transactions/{tx_id}/retry` for audited transaction records) and let the outbox worker replay them.

## Rollback
- Pause outbox worker (or set `COORDINATOR_CHAIN_RECONCILE=strict` so restarts fail fast) if reverts persist, and inspect failed payloads before replaying.
