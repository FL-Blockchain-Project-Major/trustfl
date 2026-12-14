# PITR and WAL Recovery Runbook

> [!IMPORTANT]
> Provider-specific WAL archiving destination, KMS key ARN, and retention policy require human infrastructure decisions (**BLOCKED-ON-HUMAN**).

## Symptoms
- Accidental data deletion, corruption, or failed migration requiring point-in-time recovery.

## Diagnosis
1. Identify the target recovery timestamp (UTC) prior to the incident.
2. Verify WAL archive continuity in the configured object store.

## Fix
1. Stop all API and coordinator writers.
2. Restore base backup + replay WAL up to `recovery_target_time` (provider-specific CLI: **BLOCKED-ON-HUMAN**).
3. Run `alembic current` and verify row counts.

## Rollback
- Promote the pre-incident snapshot or re-run `restore_postgres.sh` from the last verified logical backup.
