# Coordinator Failover Runbook

## Symptoms
- Active coordinator lease expires or container/pod is killed; standby coordinator takes over with incremented `fencing_token`.
- Clients log `Coordinator outage detected` once and wait for recovery with capped exponential backoff and jitter.

## Diagnosis
1. Check `coordinator_leases` table for `holder_id`, `fencing_token`, and `expires_at`.
2. In Compose, inspect coordinator container state and logs. Use `docker start <coordinator-container>` to restart only the coordinator without re-running exited dependencies.

## Client Behavior During Outage
- While the coordinator is unreachable or returns 5xx, clients keep retrying up to `FL_COORDINATOR_OUTAGE_TOLERANCE_SECONDS` (default `600`; set `0` for legacy 3-retry behavior).
- When the coordinator returns, clients automatically re-register with their existing `FL_CLIENT_ID` and Ed25519 identity (no key substitution) and reuse any cached local training result for the same round and model version.
- Configuration and authentication errors (4xx such as 401/403, enrollment rejection, invalid URL, production HTTPS refusal) still fail immediately without retrying.
- Compose client services also set `restart: "on-failure:3"` as a second line of defense.

## Fix
1. Ensure the old coordinator has self-fenced (stopped serving writes).
2. Verify the new coordinator acquired the lease (higher `fencing_token`), restored state from PostgreSQL (including the newest global model artifact), and passed startup chain reconciliation (`COORDINATOR_CHAIN_RECONCILE=strict`).
3. Confirm clients log `Coordinator recovered` and resume without manual restart.

## Rollback
- Scale down the faulty replica and allow the healthy replica to renew the lease.
