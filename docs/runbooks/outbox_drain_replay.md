# Outbox Drain and Replay Runbook

## Symptoms
- `outbox` table has growing `PENDING` or `FAILED` entries for on-chain transactions.

## Diagnosis
1. Inspect `outbox` rows with `status IN ('PENDING', 'FAILED')` and check RPC connectivity.

## Fix
1. Restore RPC endpoint health.
2. Trigger outbox worker retry or replay failed entries.

## Rollback
- Pause outbox worker if chain gas/nonce errors persist and inspect failed payloads.
