# Multi-Host WAN & Real-Cluster Restore Drill (BLOCKED-ON-HUMAN)

> **Status**: `BLOCKED-ON-HUMAN` — requires multi-host WAN infrastructure and a live Kubernetes cluster.

## Multi-Host WAN Run
1. Deploy coordinator + API + Postgres on Host A; deploy 3+ FL clients on separate WAN hosts.
2. Verify mutual TLS / signed v2 requests and measure round latency across WAN links.

## Real-Cluster Restore Drill
1. Trigger `CronJob` backup (`deploy/helm/trustfl/templates/backup-cronjob.yaml`).
2. Restore into a staging cluster using `scripts/restore_backup.sh <backup.sql>`.
3. Verify `scripts/verify_round.py --round-id <n> --api-url <url>` passes for all finalized rounds.
