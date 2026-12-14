# Restore from Backup Runbook

## Symptoms
- Database corruption or loss requiring logical backup restoration.

## Diagnosis
1. Locate the latest verified `pg_dump` archive and its SHA-256 checksum.

## Fix
1. Run `restore_postgres.sh` against a scratch database first, verify row counts and `alembic current`, then promote.

## Rollback
- Re-point `DATABASE_URL` to the previous healthy snapshot.
