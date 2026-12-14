# Coordinator Failover Runbook

## Symptoms
- Active coordinator lease expires or pod is evicted; standby coordinator takes over with incremented `fencing_token`.

## Diagnosis
1. Check `coordinator_lease` table for `holder_id`, `fencing_token`, and `expires_at`.

## Fix
1. Ensure the old coordinator has self-fenced (stopped serving writes).
2. Verify the new coordinator acquired the lease and restored state from PostgreSQL.

## Rollback
- Scale down the faulty replica and allow the healthy replica to renew the lease.
