# TrustFL Manual Deployment Setup

This guide covers the current separated deployment model: the API and
coordinator run on the control-plane host, and each edge client runs with its
own identity and dataset. Development Compose remains available for a
single-host demonstration. It is not evidence of independent data ownership or
WAN acceptance.

For production, retain the signed client registration, request signatures,
ZKP verification, API authentication, and artifact-integrity checks. Do not
enable synthetic training or `COORDINATOR_INSECURE_DEV_AUTH`.

## 1. Plan the deployment

Provide the following before starting TrustFL:

| Component | Requirement |
|---|---|
| PostgreSQL | PostgreSQL 15+ on a private network, TLS enabled, dedicated application database/user, backups configured. Both API and coordinator use it. |
| Redis | Redis 7+ reachable by the API; use authenticated TLS (`rediss://`) when supported. |
| IPFS | A private Kubo-compatible API or a supported service endpoint. Do not expose an unauthenticated Kubo RPC API to the public internet. Configure pinning/replication with the provider and test retrieval independently. |
| EVM | HTTPS JSON-RPC endpoint and deployed TrustFL contract manifest (`contracts.json`). The coordinator's EVM signing key must be authorized by those contracts. |
| TLS/DNS | HTTPS names for the API, dashboard, and coordinator. Clients need outbound HTTPS to the coordinator; no inbound edge-client port is needed. |
| ZKP artifacts | The matching `update_commitment.wasm`, `update_commitment.zkey`, and `verification_key.json` from a trusted, pinned TrustFL release. Record their SHA-256 hashes. |
| Container images | Use the same release for API, coordinator, dashboard, and edge clients. For Kubernetes, use each component's immutable image digest. |

Keep PostgreSQL, Redis, and the IPFS API on private networks. The coordinator's
public HTTPS endpoint is the only service edge clients need to reach. If TLS
terminates at a reverse proxy or ingress, restrict direct access to the
coordinator container port. Configure the proxy body limit and timeouts for
model updates (the supplied Kubernetes ingress allows up to 128 MiB).

## 2. Provision secrets and client identities

### Control-plane secrets

Use your deployment platform's secret manager. Required credentials include:

- API `API_READ_KEY`, `API_WRITE_KEY`, and `API_ADMIN_KEY` (distinct,
  high-entropy values).
- Dashboard `DASHBOARD_ACCESS_KEY`.
- Coordinator `COORDINATOR_PRIVATE_KEY` for EVM transactions. This is a
  blockchain signing key, not an Ed25519 client key. The current service reads
  it from a secret-injected environment variable; it does not directly
  integrate with an HSM/KMS signing API.
- PostgreSQL `DATABASE_URL` and Redis `REDIS_URL`, both with least-privilege
  service credentials and TLS where supported.

The published Compose file receives these values as container environment
variables. Supply them through a restricted deployment runner/secret manager,
never a committed `.env`, shell history, image, or command-line argument.
Restrict access to the Docker daemon because its administrators can inspect
container configuration. Kubernetes should use an external-secrets controller
or equivalent to populate Kubernetes Secrets.

`CLIENT_KEY_STORE` is an API-side setting. An edge client instead uses
`FL_KEY_STORE=file` or `FL_KEY_STORE=environment`. The environment mode expects
the secret manager to inject that client's `FL_PRIVATE_KEY_PEM_B64`; never use
one client's private key for another client.

### Generate one Ed25519 key on each client host

Generate and retain the private key on the edge host that owns the matching
dataset. Only send the public key to the control-plane operator. From a TrustFL
checkout with the project virtual environment:

```bash
umask 077
.venv/bin/python - <<'PY'
import json
import os
from pathlib import Path

from packages.crypto.trustfl_crypto.keys import ClientIdentity

client_id = "client_001"
key_path = Path.home() / ".local/share/trustfl/keys" / client_id / "private.pem"
key_path.parent.mkdir(parents=True, exist_ok=True)
identity = ClientIdentity.generate(client_id)
key_path.write_bytes(identity.private_key_pem)
os.chmod(key_path, 0o600)
print(json.dumps({client_id: identity.public_key_b64}))
PY
```

Use a different stable ID and private path on every client host. Keep the
private key outside the repository and restrict its parent directories. Copy
only the printed public-key JSON value to the control-plane operator. Repeat
after a protected backup/restore process if a client host is replaced; do not
silently generate a replacement identity under an already-enrolled ID.

The coordinator allowlist is a public JSON map, for example:

```json
{
  "client_001": "BASE64_RAW_ED25519_PUBLIC_KEY",
  "client_002": "ANOTHER_BASE64_RAW_ED25519_PUBLIC_KEY"
}
```

Maintain the file as `allowlist.json` on the control-plane host with
operator-only write access and read-only mounts into the coordinator. Never put
private key material in the allowlist. For published Compose, set
`COORDINATOR_ALLOWLIST_FILE` to the host path; the container mounts it at
`/etc/trustfl/allowlist.json`. For Kubernetes, create
`trustfl-client-allowlist` with key `allowlist-json`. The API client record
and coordinator allowlist are separate records and must be kept consistent.

### Enroll and activate the API record

Create the client record through the authenticated API using the ID,
federation ID, and the same base64 public key. `POST /clients/` requires the
write credential and creates a pending production enrollment. After verifying
the owner, federation, and public key, an administrator can activate it with
`PUT /clients/{client_id}/lifecycle` and `{"status":"ACTIVE"}` using the
dedicated admin credential. The federation must already exist. Retries with
the same ID, federation, and public key are idempotent; substituting another
identity for an existing ID is a conflict.

Add the same public key to the coordinator allowlist before the edge client
registers. With Kubernetes, the allowlist is injected as an environment
variable, so restart the coordinator after updating the ConfigMap and before
new clients register. Published Compose mounts the file and reads it when a
client registers. Do not enable automatic API approval to avoid the review
step.

## 3. Start the control plane with published Compose

The published file runs only the API, coordinator, and dashboard. PostgreSQL,
Redis, IPFS, the EVM endpoint, contracts, ZKP artifacts, TLS proxy, and clients
are external. It does not initialize client identities or use a shared
enrollment token.

Provide these settings through the restricted deployment environment:

| Variable | Purpose |
|---|---|
| `TRUSTFL_VERSION` | Pinned release tag for the API, coordinator, and dashboard images. |
| `DATABASE_URL`, `REDIS_URL`, `IPFS_URL` | External service endpoints. |
| `BLOCKCHAIN_RPC_URL`, `BLOCKCHAIN_CONTRACTS_DIR` | HTTPS EVM endpoint and host directory containing `contracts.json`. |
| `COORDINATOR_PRIVATE_KEY` | Secret-injected EVM signing key. |
| `API_READ_KEY`, `API_WRITE_KEY`, `API_ADMIN_KEY`, `DASHBOARD_ACCESS_KEY` | Distinct API/dashboard credentials. |
| `CLIENT_KEY_STORE` | API-side mode (`kms` or `secret_manager`). |
| `COORDINATOR_ALLOWLIST_FILE` | Host path to the public-only JSON allowlist. |
| `ZKP_ARTIFACTS_DIR` | Host directory containing the three verified ZKP files. |
| `CORS_ALLOWED_ORIGINS` | Exact dashboard origin, including scheme; no wildcard. |
| `FL_FEDERATION_ID`, `FL_MIN_CLIENTS`, `FL_NUM_CLIENTS`, `FL_NUM_ROUNDS` | Federation identity, quorum, expected total clients, and round count. |

Then validate configuration and start the services:

```bash
docker compose -f docker-compose.published.yml config --quiet
docker compose -f docker-compose.published.yml pull
docker compose -f docker-compose.published.yml up -d
docker compose -f docker-compose.published.yml ps
```

By default, host ports bind to loopback. Keep that setting when a local
reverse-proxy terminates TLS. If a separate proxy host must connect directly,
bind only to a private interface and enforce firewall rules. Set
`INTERNAL_API_URL` to an API endpoint reachable from the dashboard container
when the API is not on its Compose network. See [production deployment](production/production-deployment.md)
for image signatures, Kubernetes details, and health checks.

## 4. Run each edge client independently

The published Compose file intentionally has no client service. Install the
same pinned client image at each edge site, mount that site's private key,
dataset, and ZKP artifacts read-only, and set a unique client ID. A client
needs outbound HTTPS to the coordinator only; it does not receive another
owner's data or key.

Example (replace the digest and paths with the verified release and that
client's local paths):

```bash
docker run --rm \
  --name trustfl-client-001 \
  --env ENVIRONMENT=production \
  --env FL_KEY_STORE=file \
  --env FL_CLIENT_ID=client_001 \
  --env FL_FEDERATION_ID=fed-default \
  --env FL_COORDINATOR_URL=https://coordinator.example.com \
  --env FL_IDENTITY_PATH=/run/trustfl/private.pem \
  --env FL_DATASET_DIR=/data/visdrone \
  --env FL_NUM_CLIENTS=1 \
  --env FL_LOCAL_EPOCHS=1 \
  --env FL_MAX_SAMPLES=50 \
  --env ZKP_ARTIFACTS_DIR=/zkp-artifacts \
  --mount "type=bind,src=$HOME/.local/share/trustfl/keys/client_001/private.pem,dst=/run/trustfl/private.pem,readonly" \
  --mount type=bind,src=/srv/datasets/client_001,dst=/data/visdrone,readonly \
  --mount type=bind,src=/srv/trustfl/zkp-artifacts,dst=/zkp-artifacts,readonly \
  'ghcr.io/fl-blockchain-project-major/trustfl/client@sha256:<verified-client-image-digest>'
```

If a private CA signed the coordinator certificate, mount its CA bundle and set
`FL_CA_BUNDLE` to the in-container path. Do not disable certificate checking.
Production clients reject non-loopback plain HTTP, missing ZKP artifacts,
missing/invalid identities, and automatically generated client IDs.

On an edge client, `FL_NUM_CLIENTS=1` means do not shard that owner's local
dataset across hypothetical local replicas. On the coordinator, set
`FL_NUM_CLIENTS` to the total participating clients and
`FL_MIN_CLIENTS <= FL_NUM_CLIENTS`. Configure `FL_MAX_SAMPLES`, epochs, image
size, batch size, learning rate, and model weights consistently with the
experiment record. Use a separate held-out validation partition; never point
the validation path at training data or use test data for fitting. Synthetic
training is disabled by default and forbidden in production.

## 5. Kubernetes deployment

The Kustomize and Helm workloads expect the following objects in namespace
`trustfl` before their Deployments start:

| Object | Required keys/files |
|---|---|
| Secret `trustfl-api-keys` | `read-key`, `write-key`, `admin-key` |
| Secret `trustfl-db` | `url` |
| Secret `trustfl-redis` | `url` |
| Secret `trustfl-coordinator-keys` | `private-key` |
| Secret `trustfl-dashboard-keys` | `read-key`, `access-key` |
| ConfigMap `trustfl-client-allowlist` | `allowlist-json`, public keys only |
| ConfigMap `trustfl-contracts` | `contracts.json` |
| PVC `trustfl-zkp-artifacts` | verified ZKP files mounted read-only at `/zkp-artifacts` |
| TLS Secrets | `trustfl-api-tls`, `trustfl-coordinator-tls`, `trustfl-dashboard-tls` |

Use an external secret controller for the Secrets. If creating them manually,
write files with mode `0600` in a protected temporary directory and use
`kubectl create secret generic ... --from-env-file=<protected-file>`; the
environment-file keys must match the table. Do not pass secret values via
`--from-literal`, shell arguments, Helm values, or ConfigMaps.

Create the namespace and public configuration objects from protected,
operator-reviewed files:

```bash
kubectl create namespace trustfl --dry-run=client -o yaml | kubectl apply -f -
kubectl -n trustfl create configmap trustfl-client-allowlist \
  --from-file=allowlist-json=/secure/path/allowlist.json \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n trustfl create configmap trustfl-contracts \
  --from-file=contracts.json=/secure/path/contracts.json \
  --dry-run=client -o yaml | kubectl apply -f -
```

Kubernetes ConfigMaps are limited to 1 MiB. The repository's ZKP WASM file is
larger than that, so store the verified ZKP artifacts on a read-only PVC
instead. Use your cluster's supported storage class and sufficient capacity:

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: trustfl-zkp-artifacts
  namespace: trustfl
spec:
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 1Gi
```

Apply the claim, then use a temporary pod that mounts this claim read-write to
copy the three verified files into its `/zkp-artifacts` directory:

```bash
kubectl apply -f - <<'YAML'
apiVersion: v1
kind: Pod
metadata:
  name: trustfl-zkp-seed
  namespace: trustfl
spec:
  restartPolicy: Never
  containers:
    - name: seed
      image: busybox:1.36
      command: ["sh", "-c", "sleep 3600"]
      volumeMounts:
        - name: zkp-artifacts
          mountPath: /zkp-artifacts
  volumes:
    - name: zkp-artifacts
      persistentVolumeClaim:
        claimName: trustfl-zkp-artifacts
YAML
kubectl -n trustfl wait --for=condition=Ready pod/trustfl-zkp-seed --timeout=120s
kubectl -n trustfl cp packages/zkp/artifacts/update_commitment.wasm \
  trustfl-zkp-seed:/zkp-artifacts/update_commitment.wasm
kubectl -n trustfl cp packages/zkp/artifacts/update_commitment.zkey \
  trustfl-zkp-seed:/zkp-artifacts/update_commitment.zkey
kubectl -n trustfl cp packages/zkp/artifacts/verification_key.json \
  trustfl-zkp-seed:/zkp-artifacts/verification_key.json
kubectl -n trustfl exec trustfl-zkp-seed -- \
  sh -c 'chmod 0444 /zkp-artifacts/update_commitment.wasm /zkp-artifacts/update_commitment.zkey /zkp-artifacts/verification_key.json && sha256sum /zkp-artifacts/*'
kubectl -n trustfl delete pod trustfl-zkp-seed
```

Save and compare the reported hashes with the trusted release artifact record.
Delete the temporary pod before deploying the coordinator, and mount the claim
read-only in the coordinator. The coordinator manifests refer to this
pre-provisioned claim; they do not create or populate it. Do not put proofs,
private keys, or per-run proving output in the image or ConfigMaps.

The Kustomize base `trustfl-config` supplies federation ID/counts, RPC, IPFS,
and CORS values. Set `fl-min-clients`, `fl-num-clients`, `fl-num-rounds`, and
`federation-id` to the actual deployment before applying. The production
overlay replaces API/coordinator/dashboard hostnames and endpoint settings;
the renderer validates HTTPS endpoints, hostnames, and all four immutable
image digests without rewriting the source overlay.

```bash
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
kubectl apply --dry-run=server -f /secure/path/trustfl-rendered.yaml
kubectl apply -f /secure/path/trustfl-rendered.yaml
kubectl -n trustfl rollout status deployment/trustfl-api
kubectl -n trustfl rollout status deployment/trustfl-coordinator
kubectl -n trustfl rollout status deployment/trustfl-dashboard
```

The `CLIENT_IMAGE_DIGEST` is for the independently run edge image; the current
Kubernetes manifests do not deploy edge clients. The coordinator intentionally
remains single-replica. For Helm, pre-create the same Secrets, allowlist
ConfigMap, contracts ConfigMap, and PVC, then set `api.image.digest`,
`coordinator.image.digest`, and `dashboard.image.digest` separately. Set
`config.ipfsUrl`, `config.blockchainRpcUrl`, `config.corsAllowedOrigins`, and
the federation values in a non-secret values file. Never use one component's
digest for every image.

## 6. Verify, operate, and recover

- Check `/health/ready` on the API, `/health` on the coordinator, and the
  container/pod health state from the same network that clients use.
- Register each client and confirm it is active in the API before expecting
  rounds to start. The coordinator allowlist approves client IDs; the shared
  PostgreSQL client record is authoritative for the active public key.
- For independent WAN acceptance, test from genuinely separate networks and
  hosts. Record TLS chain validation, DNS, external dependency access, client
  training, coordinator aggregation, and restart/recovery evidence. Compose
  and localhost tests do not count as WAN acceptance.
- Record image digests, configuration, dependency versions, dataset manifest
  and split hashes, ZKP artifact hashes, hardware, and seeds for reproducible
  experiments. Do not publish private datasets, private keys, or proving
  artifacts.

**Lifecycle synchronization:** Each production coordinator registration and
signed request checks the current API client record in the shared PostgreSQL
database under a row-level shared lock. Suspension, revocation, key expiry,
and key replacement deny the old key on the next authorization check; database
errors fail closed. For rotation, the API moves the replacement key to
`PENDING`; after administrative activation, replace the client-side key and
re-register. The coordinator installs that new key only after its signed
registration proof matches the active database record. A restart restores
current database state; it does not reactivate an obsolete key. The
coordinator allowlist remains an operator-managed client-ID gate. The
blockchain registry retains its original registration record and is not the
live source for key-version authorization. See the
[production lifecycle boundary](production/production-deployment.md#client-key-rotation-and-revocation-boundary).

### Official service references

- [PostgreSQL 15 documentation](https://www.postgresql.org/docs/15/)
- [Redis connection URLs](https://redis.io/docs/latest/develop/clients/connection-urls/)
- [Kubo RPC API](https://docs.ipfs.tech/reference/kubo/rpc/)
- [Ethereum JSON-RPC](https://ethereum.org/developers/docs/apis/json-rpc/)
- [Docker Compose profiles](https://docs.docker.com/compose/how-tos/profiles/)
- [Kubernetes Secrets](https://kubernetes.io/docs/concepts/configuration/secret/)
- [Kubernetes Ingress](https://kubernetes.io/docs/concepts/services-networking/ingress/)
- [Kubernetes NetworkPolicies](https://kubernetes.io/docs/concepts/services-networking/network-policies/)
- [Kustomize](https://kubectl.docs.kubernetes.io/references/kustomize/)
- [Helm chart templates](https://helm.sh/docs/chart_template_guide/)
