# Stuck Round Runbook

## Symptoms
- Round remains in `ACTIVE`, `VALIDATING`, or `AGGREGATING` beyond `round_timeout_seconds`.

## Diagnosis
1. Check coordinator logs for shape-mismatch quarantine or chain RPC errors.
2. Query `/metrics` for `trustfl_round_aggregations_total` and pending update count.

## Fix
1. If a client update is malformed, verify it was quarantined; if coordinator is wedged, restart the coordinator pod to trigger lease recovery.

## Rollback
- Re-open or fail the round via admin API and advance to the next round.
