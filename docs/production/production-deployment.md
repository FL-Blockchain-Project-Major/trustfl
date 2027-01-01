# TrustFL Production Deployment Guide

> **Status:** Deployment manifests are templates and require operator-provisioned external
> dependencies, secrets, TLS, a public-only client allowlist, and a read-only ZKP artifact
> volume before they can start. Follow [Manual Deployment Setup](../MANUAL_DEPLOYMENT_SETUP.md)
> for the current end-to-end provisioning sequence. No WAN acceptance or HA is claimed
> without tests in the target environment.

---

## Table of Contents

1. [External Dependency Requirements](#1-external-dependency-requirements)
2. [Secrets Management](#2-secrets-management)
3. [Container Image Preparation](#3-container-image-preparation)
4. [Kubernetes Deployment](#4-kubernetes-deployment)
5. [Database Migrations](#5-database-migrations)
6. [Production Validation Checklist](#6-production-validation-checklist)
7. [Rolling Upgrades and Rollback](#7-rolling-upgrades-and-rollback)
8. [Key Rotation and Revocation](#8-key-rotation-and-revocation)
9. [Incident Response](#9-incident-response)
10. [Known Limitations](#10-known-limitations)

---

## 1. External Dependency Requirements

TrustFL requires these external services to be provisioned **before** deployment:

| Service | Minimum requirement | Notes |
|:--------|:--------------------|:------|
| **PostgreSQL** | 15+ with connection pooling (PgBouncer recommended) | HA with streaming replication for production. WAL/PITR for RPO ≤ 15 min |
| **Redis** | 7+ (Sentinel or Cluster for HA) | Used for distributed rate limiting only. Can be restarted without data loss |
| **Blockchain RPC** | Any EVM-compatible endpoint | Two providers recommended for failover. Infura, Alchemy, or self-hosted |
| **IPFS / Artifact Storage** | Pinning service (Pinata, Web3.Storage) or replicated IPFS cluster | Local IPFS is development-only |
| **Container Registry** | GHCR, ECR, or GCR | Images published by the CI pipeline |
| **Secrets Manager** | GCP Secret Manager, AWS Secrets Manager, or HashiCorp Vault | Prefer an external secrets controller for Kubernetes; never put secret values in ConfigMaps or Helm values |
| **TLS Certificates** | cert-manager + Let's Encrypt or managed cert service | Required for HTTPS ingress |
| **DNS** | A/CNAME records for `api.`, `coordinator.`, and `dashboard.` hostnames | |

---

## 2. Secrets Management

### Required secrets

All secrets must be injected at runtime through your secrets manager — never committed
to source control or baked into container images.

| Secret name | Description | Rotation frequency |
|:------------|:------------|:-------------------|
| `API_READ_KEY` | Bearer token for read-scoped API access | 90 days |
| `API_WRITE_KEY` | Bearer token for write-scoped API access | 90 days |
| `API_ADMIN_KEY` | Bearer token for administrative API access | 30 days |
| `COORDINATOR_PRIVATE_KEY` | EVM signing private key used by the coordinator for contract transactions | On compromise only |
| Edge client private key | One unique Ed25519 PEM key per client host; never copied to the API/coordinator | On compromise or planned rotation |
| `DASHBOARD_ACCESS_KEY` | Bearer token for dashboard proxy access | 90 days |
| `DATABASE_URL` | PostgreSQL connection string with credentials | On password rotation |
| `REDIS_URL` | Redis connection string with password | 90 days |

`COORDINATOR_ENROLLMENT_ALLOWLIST` is public enrollment data, not a secret. It is
provided as a public-only JSON ConfigMap/file and maps client IDs to base64
Ed25519 public keys. `CLIENT_KEY_STORE` configures API-side key-management
behavior; independent client processes instead use `FL_KEY_STORE=file` or
`FL_KEY_STORE=environment`.

### Key injection for Kubernetes

Use External Secrets Operator (ESO) or Secrets Store CSI Driver to sync secrets
from your cloud provider:

```yaml
# Example: GCP Secret Manager via ESO
apiVersion: external-secrets.io/v1beta1
kind: ExternalSecret
metadata:
  name: trustfl-api-keys
  namespace: trustfl
spec:
  refreshInterval: 1h
  secretStoreRef:
    name: gcp-secret-manager
    kind: ClusterSecretStore
  target:
    name: trustfl-api-keys
  data:
    - secretKey: read-key
      remoteRef:
        key: trustfl-api-read-key
    - secretKey: write-key
      remoteRef:
        key: trustfl-api-write-key
    - secretKey: admin-key
      remoteRef:
        key: trustfl-api-admin-key
```

### Key rotation procedure

1. Generate new credentials in your secrets manager.
2. Update the secret version — ESO/CSI driver will sync to the cluster.
3. Trigger a rolling restart: `kubectl rollout restart deployment/trustfl-api -n trustfl`
4. For coordinator private key rotation: coordinate with client allowlist update (see §8).
5. Verify all health probes pass after restart.
6. Revoke the old secret version after confirming stability (minimum 1 hour window).

> [!CAUTION]
> Never rotate the `COORDINATOR_PRIVATE_KEY` without simultaneously updating the
> allowlist and communicating the new key to enrolled clients. An in-flight round
> will fail if the signing key changes mid-round.

---

## 3. Container Image Preparation

### Verify image signatures before deployment

All release images are signed with Cosign. Verify before pulling:

```bash
export TRUSTFL_VERSION=0.1.0
export IMAGE_REGISTRY=ghcr.io/fl-blockchain-project-major/trustfl

for service in api coordinator client dashboard; do
  cosign verify \
    --certificate-identity-regexp="https://github.com/FL-Blockchain-Project-Major/trustfl" \
    --certificate-oidc-issuer="https://token.actions.githubusercontent.com" \
    "${IMAGE_REGISTRY}/${service}:${TRUSTFL_VERSION}"
done
```

### Pin images by digest (required for production)

Never deploy with a mutable tag like `latest`. Get the digest and pin it:

```bash
# Get digest for a pinned tag
export DIGEST=$(crane digest "${IMAGE_REGISTRY}/api:${TRUSTFL_VERSION}")
echo "api image: ${IMAGE_REGISTRY}/api@${DIGEST}"
```

Update your Kustomize overlay or Helm values to use `@sha256:<digest>`.

---

## 4. Kubernetes Deployment

### Prerequisites

- `kubectl` configured for your cluster
- `kustomize` v5+ or `kubectl kustomize`
- Namespace `trustfl` created before pre-provisioning Secrets, ConfigMaps, TLS,
  and storage; the Kustomize base also declares this namespace
- External Secrets Operator or equivalent secrets provisioned (§2)

### Prepare prerequisites and deploy with Kustomize

The manifests reference externally provisioned Kubernetes objects. Create
namespace `trustfl`, the named Secrets, the public allowlist/contract
ConfigMaps, and the `trustfl-zkp-artifacts` PVC before deploying. The ZKP
`update_commitment.wasm` is larger than Kubernetes' 1 MiB ConfigMap limit, so
do not package ZKP files in a ConfigMap. See the manual guide for the PVC
population procedure and exact object keys. Create the three TLS Secrets before
applying the Deployments.

```bash
# Render with validated hostnames, endpoints and immutable per-image digests.
# The script uses a temporary copy and does not rewrite the overlay.
export API_HOST=api.example.com
export COORDINATOR_HOST=coordinator.example.com
export DASHBOARD_HOST=dashboard.example.com
export BLOCKCHAIN_RPC_URL=https://rpc.example.com
export CORS_ALLOWED_ORIGINS=https://dashboard.example.com
export IPFS_URL=https://ipfs.example.com
export API_IMAGE_DIGEST='sha256:<actual-64-lowercase-hex-digest>'
export COORDINATOR_IMAGE_DIGEST='sha256:<actual-64-lowercase-hex-digest>'
export CLIENT_IMAGE_DIGEST='sha256:<actual-64-lowercase-hex-digest>'
export DASHBOARD_IMAGE_DIGEST='sha256:<actual-64-lowercase-hex-digest>'
.venv/bin/python scripts/render_k8s.py > /secure/path/trustfl-rendered.yaml

# Create the TLS Secrets before Deployments reference them. Or use cert-manager.
kubectl -n trustfl create secret tls trustfl-api-tls \
  --cert=/secure/certs/api.crt --key=/secure/certs/api.key
kubectl -n trustfl create secret tls trustfl-coordinator-tls \
  --cert=/secure/certs/coordinator.crt --key=/secure/certs/coordinator.key
kubectl -n trustfl create secret tls trustfl-dashboard-tls \
  --cert=/secure/certs/dashboard.crt --key=/secure/certs/dashboard.key

# Review the rendered resources, then server-side dry run and apply.
kubectl apply --dry-run=server -f /secure/path/trustfl-rendered.yaml
kubectl apply -f /secure/path/trustfl-rendered.yaml
```

### Deploy with Helm

Secrets must be pre-provisioned via External Secrets Operator or your cloud
secret manager integration (`trustfl-api-keys`, `trustfl-coordinator-keys`,
`trustfl-dashboard-keys`, `trustfl-db`, `trustfl-redis`). Also provision the
`trustfl-client-allowlist` ConfigMap, `trustfl-contracts` ConfigMap, and
`trustfl-zkp-artifacts` PVC. Never pass credentials via `--set` or plaintext
values files.

```bash
# Each component must use its own immutable image digest.
export API_DIGEST="$(crane digest ghcr.io/fl-blockchain-project-major/trustfl/api:0.1.0)"
export COORDINATOR_DIGEST="$(crane digest ghcr.io/fl-blockchain-project-major/trustfl/coordinator:0.1.0)"
export DASHBOARD_DIGEST="$(crane digest ghcr.io/fl-blockchain-project-major/trustfl/dashboard:0.1.0)"

# Install or upgrade with per-component digests and non-secret settings:
helm upgrade --install trustfl deploy/helm/trustfl \
  --namespace trustfl --create-namespace \
  --set-string api.image.digest="${API_DIGEST}" \
  --set-string coordinator.image.digest="${COORDINATOR_DIGEST}" \
  --set-string dashboard.image.digest="${DASHBOARD_DIGEST}" \
  --set-string config.blockchainRpcUrl="${BLOCKCHAIN_RPC_URL}" \
  --set-string config.ipfsUrl="${IPFS_URL}" \
  --set-string config.corsAllowedOrigins="${CORS_ALLOWED_ORIGINS}"
```

### Verify deployment health

```bash
# Wait for rollout
kubectl rollout status deployment/trustfl-api -n trustfl
kubectl rollout status deployment/trustfl-coordinator -n trustfl

# Check all pods are Running
kubectl get pods -n trustfl

# Verify API readiness
kubectl exec -n trustfl deploy/trustfl-api -- \
  python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/ready')"
```

---

## 5. Database Migrations

Alembic manages schema migrations. Always run migrations **before** deploying a new
coordinator or API version.

In Compose (including staging overlays), the one-shot `migrate` service runs
`scripts/migrate.sh` (`alembic -c apps/api/alembic.ini upgrade head`) automatically
before `api` and `coordinator` start (`db -> migrate -> api -> coordinator`).
It is safe to re-run and refuses to silently stamp a database that already has
application tables without an `alembic_version` table.

```bash
# Run as a one-off Job in Kubernetes (recommended; matches Helm migration-job.yaml)
kubectl run trustfl-migrate \
  --image=ghcr.io/fl-blockchain-project-major/trustfl/api:${TRUSTFL_VERSION} \
  --restart=Never \
  --env="DATABASE_URL=${DATABASE_URL}" \
  --command -- bash scripts/migrate.sh

# Wait for completion
kubectl wait pod/trustfl-migrate --for=condition=Succeeded --timeout=120s
kubectl logs pod/trustfl-migrate
kubectl delete pod/trustfl-migrate
```

### Rollback migrations

```bash
# Roll back one migration step
kubectl run trustfl-migrate-down \
  --image=ghcr.io/fl-blockchain-project-major/trustfl/api:${TRUSTFL_VERSION} \
  --restart=Never \
  --env="DATABASE_URL=${DATABASE_URL}" \
  --command -- alembic -c apps/api/alembic.ini downgrade -1
```

> [!WARNING]
> Migration rollback may be destructive for schema changes that drop columns or tables.
> Always take a PostgreSQL backup (see `docs/production/backup-and-restore.md`) before
> running `downgrade`.

---

## 6. Production Validation Checklist

After deployment, verify every item before declaring production-ready:

### Security gates

- [ ] `ENVIRONMENT=production` is set in all application containers
- [ ] `COORDINATOR_REQUIRE_ZKP=true` — verified via `/health/ready`
- [ ] `COORDINATOR_INSECURE_DEV_AUTH=false`
- [ ] `API_LEGACY_AUTH_COMPAT=false`
- [ ] `CLIENT_ENROLLMENT_AUTO_APPROVE=false`
- [ ] All API keys are ≥ 32 characters, randomly generated, stored only in secrets manager
- [ ] Coordinator private key is from a KMS/HSM or secrets manager, not hardcoded
- [ ] No Hardhat devchain in the production stack

### Functional validation

```bash
# Confirm unauthenticated access is rejected
curl -i http://api.trustfl.example.com/federations/
# Expected: HTTP 401

# Confirm authenticated read works
curl -H "Authorization: Bearer ${API_READ_KEY}" https://api.trustfl.example.com/health/ready
# Expected: HTTP 200 {"status": "ready"}

# Confirm admin-only endpoint rejects read key
curl -i -X DELETE \
  -H "Authorization: Bearer ${API_READ_KEY}" \
  https://api.trustfl.example.com/clients/some-client
# Expected: HTTP 403

# Confirm invalid ZKP proof is rejected (not bypassed)
# Submit a client update with an invalid proof and verify status is REJECTED
```

### FL lifecycle validation

```bash
# After running a full federation round:
curl -H "Authorization: Bearer ${API_READ_KEY}" \
  https://api.trustfl.example.com/rounds/federation/fed-default | \
  python3 -c "import json,sys; d=json.load(sys.stdin); print([r['status'] for r in d['data']])"
# Expected: contains 'FINALIZED' entries

# Verify blockchain confirmation
curl -H "Authorization: Bearer ${API_READ_KEY}" \
  "https://api.trustfl.example.com/blockchain/transactions?limit=10" | \
  python3 -c "import json,sys; d=json.load(sys.stdin); print([(t['function_name'],t['status']) for t in d['data']])"
# Expected: ('finalizeRound', 'CONFIRMED') entries
```

---

## 7. Rolling Upgrades and Rollback

### API rolling upgrade (zero-downtime)

```bash
# Update the image tag
kubectl set image deployment/trustfl-api api=ghcr.io/fl-blockchain-project-major/trustfl/api:NEW_VERSION -n trustfl

# Monitor rollout (waits for readinessProbe)
kubectl rollout status deployment/trustfl-api -n trustfl --timeout=5m

# Rollback if needed
kubectl rollout undo deployment/trustfl-api -n trustfl
```

### Coordinator upgrade (requires brief downtime)

The coordinator uses `Recreate` strategy. The old pod terminates before the new one starts,
ensuring the DB fencing lease is released.

```bash
# Upgrade coordinator (the Recreate strategy handles lease release)
kubectl set image deployment/trustfl-coordinator coordinator=\
ghcr.io/fl-blockchain-project-major/trustfl/coordinator:NEW_VERSION -n trustfl

# Monitor (expect brief downtime while the old pod stops and new one starts)
kubectl rollout status deployment/trustfl-coordinator -n trustfl --timeout=5m
```

> [!IMPORTANT]
> Never run two coordinator instances simultaneously. The database fencing lease prevents
> dual execution, but it is better to avoid the situation entirely.

---

## 8. Key Rotation and Revocation

### API bearer token rotation

1. Create new tokens in your secrets manager.
2. Update the secret — ESO/CSI will sync automatically.
3. Trigger API rollout: `kubectl rollout restart deployment/trustfl-api -n trustfl`
4. Revoke old tokens in the secrets manager after confirming the rollout succeeded.

### Coordinator signing key rotation

> [!CAUTION]
> This is the EVM transaction-signing key, not the coordinator's client
> enrollment allowlist. Rotating it can affect contract transactions; complete
> or abort the current round first and follow the contract owner's key policy.

1. Wait for the current round to reach `FINALIZED` or manually abort with `FAILED`.
2. Generate and authorize the replacement EVM signer according to the deployed contracts.
3. Update the `COORDINATOR_PRIVATE_KEY` secret.
4. Restart the coordinator (Recreate strategy) and verify its contract permissions and
   transaction path before resuming the federation.

### Client key rotation and revocation boundary

Production coordinator authorization is synchronized to the API's shared
PostgreSQL database, not to a long-lived in-memory lifecycle cache. Each signed
registration and request reads the current client row under a shared row lock;
only an active, unexpired key bound to the coordinator's federation is accepted.
For updates, the coordinator holds that lock from the authorization check
through durable recording and blockchain submission. Lifecycle/key changes
take an exclusive row lock, serializing them with an in-flight authorized
update. A database error fails closed. After `SUSPENDED`, `REVOKED`, or key
expiry commits, subsequent signed requests with the old identity are rejected
without restarting the coordinator.

Key rotation changes the API record to the replacement key and `PENDING`;
there is no overlap window in which the old key remains accepted. After an
administrator activates the new key, provision it on the client and re-register
with a fresh proof of possession. The coordinator updates its cached key only
when the signed registration matches the current active database key. A restart
restores the current API key and still performs live checks. The operator
allowlist remains a client-ID gate; its old key value is not authoritative after
the API activates a rotated key. The blockchain ClientRegistry has no key
version field and retains its registration record; it is not the source of
request signature authorization. Continue to require the coordinator's
signature, ZKP, API authentication, and blockchain checks.

### Emergency credential replacement

If a credential is suspected compromised:
1. Immediately rotate the affected secret in your secrets manager.
2. Force restart all services using that secret.
3. Review audit logs for unauthorized access in the period since the last known-good rotation.
4. File an incident report per your organization's security policy.
5. After securing the system, perform a post-incident review.

---

## 9. Incident Response

See `docs/production/disaster-recovery.md` for the full DR procedure.

Quick reference for common incidents:

| Incident | Immediate action |
|:---------|:-----------------|
| Coordinator lease stuck | Delete the `coordinator_leases` row for `fed-default` after verifying no coordinator is running |
| API returning 500 for all requests | Check DB connectivity; restart API; check logs |
| ZKP rejection spike | Check ZKP artifacts are mounted; verify `verify-cli.js` is accessible |
| Blockchain outbox not draining | Check RPC endpoint connectivity; check outbox retry logs |
| Data integrity concern | Freeze ingress, take DB backup, engage DR procedure |

---

## 10. Known Limitations

The following limitations are documented and not yet resolved:

| Limitation | Impact | Mitigation |
|:-----------|:-------|:-----------|
| **Coordinator is single-instance** | Coordinator downtime = FL pause | Recreate deployment keeps downtime minimal; DB lease prevents split-brain |
| **ZKP verification is ~1.4s/call** | Limits client update throughput at high client counts | Acceptable for the current scale; batch verification or native implementation required for 100+ concurrent clients |
| **IPFS replication is operator-managed** | An endpoint health check and `IPFS_MIN_REPLICAS` setting do not prove that every artifact is durably replicated | Verify pin/replication and retrieval behavior with the selected provider before production |
| **Blockchain registry has no client key versions** | The on-chain record retains the original public-key string; current authorization is enforced by the API database and coordinator signature checks | Treat the chain record as audit/contract state, not as the active public-key authority; include contract migration if on-chain key rotation becomes a requirement |
| **ZKP files exceed ConfigMap limit** | The WASM artifact is over 1 MiB and cannot be mounted from a Kubernetes ConfigMap | Provision the read-only `trustfl-zkp-artifacts` PVC and populate it with the verified artifacts |
| **No horizontal scalability demonstrated** | Cannot claim HA without evidence | Multi-instance API has been configured; coordinator cannot scale horizontally by design |
| **Blockchain confirmation latency** | 15s–60s per tx; serialized multi-client rounds took 3:23–5:00 min on Sepolia | Set `FL_ROUND_TIMEOUT_SECONDS` strictly higher than `(tx confirmation time × clients + training)`. Default 60s cannot work on Sepolia (`docker-compose.sepolia.yml` sets `300`, though round 2 ran right up to 300s). |
| **Coordinator chain reconciliation** | If DB state and chain diverge (reset/redeployed chain or wrong manifest), retrying reverts loops indefinitely | Keep `COORDINATOR_CHAIN_RECONCILE=strict` (default) so startup fails fast on mismatch; use `warn` or `off` only during controlled diagnosis. |
| **Dashboard has no rate limiting** | DoS risk on the proxy endpoint | Add `nginx.ingress.kubernetes.io/limit-rps` annotation in production |
| **No automated secret expiry alerts** | Stale credentials go undetected | Configure secrets manager to alert 14 days before expiry |

---

## 11. Round Lifecycle State Consistency & Invariants

TrustFL enforces a strictly ordered, deterministic state machine across the coordinator, control-plane database, and smart contracts:

```
[CREATED] ──> [COLLECTING] ──> [VALIDATING] ──> [AGGREGATING] ──> [COMMITTING]
                                                                        │
                                                                        ▼
[FINALIZED] <────────────────────────────────────────────────────── [COMPLETED]
     ▲
     └── (On-chain finalizeRound confirmed + finalized_at recorded)
```

### Round Status Definitions

| Status | Type | Meaning | Transition Triggers |
| :--- | :--- | :--- | :--- |
| `CREATED` | Intermediate | Round registered in database | `start_round()` initialized |
| `COLLECTING` | Intermediate | Client window open; accepting signed updates | Min active clients registered |
| `VALIDATING` | Intermediate | Signatures, update bounds, and ZKPs verified | Collection deadline or client quorum met |
| `AGGREGATING`| Intermediate | Running FedAvg algorithm across validated updates | Update verification complete |
| `COMMITTING` | Intermediate | Storing global model parameters in artifact store | FedAvg algorithm completed |
| `COMPLETED` | Intermediate | Off-chain aggregation and artifact storage complete | Global model artifact persisted to IPFS/S3 |
| `FINALIZED` | **Terminal** | **On-chain `finalizeRound` confirmed on contract** | `TrainingRoundRegistry` receipt confirmed |
| `FAILED` | Terminal | Quorum lost, invalid update, or terminal timeout | Irrecoverable fault |
| `RECOVERY_REQUIRED` | Transient | Coordinator interrupted during active phase | Lease loss or RPC timeout |

### Operational & Acceptance Invariants
1. **Strict Finality Gate**: A round MUST NOT be reported as `FINALIZED` until its on-chain transaction receipt is confirmed (`status == "CONFIRMED"`).
2. **Persistence Guarantee**: If on-chain finalization is delayed or failing, the round remains in `COMPLETED` (or `RECOVERY_REQUIRED`), preventing false-positive completion reporting.
3. **E2E Acceptance**: All three rounds must achieve `FINALIZED` with corresponding confirmed on-chain transactions and verified client updates.

