# TrustFL Operations and Command Reference

## Local stack

```bash
cp .env.example .env
docker compose config
docker compose up --build
```

Services and local ports:

| Service | Port | Purpose |
| --- | ---: | --- |
| Dashboard | 3000 | Next.js operations console |
| API | 8000 | FastAPI control plane and OpenAPI |
| Coordinator | 8100 | FL registration, rounds, and signed updates |
| Hardhat | 8545 | Development EVM node only |
| IPFS gateway | 8081 | Loopback-only artifact gateway (the API remains container-internal) |
| PostgreSQL | 5432 | Control-plane metadata |

The Compose stack is a development/integration environment. It uses a local
Hardhat chain, development credentials, a single coordinator, and local
persistence volumes. Published ports are loopback-only; IPFS's API is container-internal.
Do not expose it to the public internet. Production TLS ingress must enforce HTTPS and HSTS.
For safe IPFS diagnostics, run `docker compose exec ipfs ipfs id`; do not publish port 5001.

The published-image stack is separate from this local profile. It runs with
`ENVIRONMENT=production`, requires explicit secrets and origins, and expects a
real EVM RPC endpoint plus a deployed `contracts.json` manifest. It deliberately
does not start Hardhat or use Hardhat's public development key.

`FL_MAX_CLIENT_WEIGHT_SHARE` (default `0.5`) clips a client’s effective FedAvg
weight only after all updates are collected. This makes the defense independent
of submission order; `FL_MAX_NUM_EXAMPLES_PER_UPDATE` remains the hard input cap.

If chain finalization fails, the coordinator retries with exponential backoff,
bounded by `FL_FINALIZE_MAX_RETRIES`. A terminal `finalization.terminal_error`
in authenticated coordinator status means the round is frozen without re-aggregation.
Investigate the chain transaction/state, repair the chain connection or state, then
restart the coordinator only after confirming the round can be finalized.

The generated Ethers declarations in `packages/contracts/types/ethers-contracts`
are intentionally tracked so downstream consumers can use the deployed ABI without
running Hardhat. Contract CI compiles first and fails if generation changes them.
Each on-chain round preserves `inputModelVersion` (the model clients trained from)
and `outputModelVersion` (the finalized aggregate); do not treat the latter as a
replacement for input provenance.

## Checks

```bash
ruff check .
pytest tests/
make check
make lint
cd apps/dashboard && npm test && npm run build
cd packages/contracts && npm test && npm run compile
docker compose config
docker compose build
```

## Production readiness boundary

Production-ready foundations include signed update enforcement, canonical
artifact hashes, PostgreSQL migrations, request-size/rate-limit middleware,
role-scoped API keys, storage integrity checks, contract audit records, and
the read-only dashboard.

The following remain deployment responsibilities or deferred capabilities:

- Use an external secret manager/KMS/HSM for coordinator keys and API keys.
- Terminate TLS at a reverse proxy or managed ingress.
- Use HA PostgreSQL, backups, monitoring, and tested recovery procedures.
- Use a managed/pinned IPFS service or an approved object-storage adapter.
- Deploy contracts to a reviewed network and manage ABI/address configuration.
- Add a durable blockchain outbox/reconciliation worker before claiming
  database/chain atomicity.
- Provision the reviewed ZKP verification key and verifier command
  (`ZKP_ARTIFACTS_DIR`, `ZKP_VERIFY_COMMAND`) before production startup.
- Add an identity provider if operator identity, token rotation, tenant
  isolation, and per-user audit attribution are required.

## Troubleshooting

- If the dashboard shows `Dashboard API is unavailable`, verify API health at
  `/health/`, `INTERNAL_API_URL`, and the server-side read key.
- If blockchain rows are empty, check that the coordinator can reach Hardhat or
  the configured RPC and that its transaction audit callback can reach the API.
- If updates are rejected, inspect coordinator logs for signature, round,
  nonce, model-version, or artifact-hash validation failures.
- If Compose cannot bind port 8100, stop the unrelated process or change the
  host-side port mapping with `COORDINATOR_HOST_PORT=18100`; clients continue
  to use the internal `coordinator:8100` address.
- Compose uses `FL_FEDERATION_ID=fed-default` for the coordinator, clients,
  PostgreSQL records, API queries, and dashboard. Set the same value for every
  service when running another federation.
# Operations security notes

The coordinator requires per-client Ed25519 signatures and an operator-managed
public-key allowlist. Production enrollment uses a signed proof of possession;
there is no shared production enrollment token. The legacy token flow is
development-only and requires explicitly enabling
`COORDINATOR_INSECURE_DEV_AUTH`; never enable it in production.

Set `API_AUTH_REQUIRED=true` with distinct `API_READ_KEY`, `API_WRITE_KEY`, and
`API_ADMIN_KEY`. The dashboard server proxy uses the read key internally and
only exposes read-only API prefixes. Set `DASHBOARD_ACCESS_KEY` to protect that
proxy when it is published.

`FL_MAX_NUM_EXAMPLES_PER_UPDATE` (default 1,000,000) caps client-reported
sample counts before FedAvg, limiting a single client’s influence. A round with
fewer than `FL_MIN_CLIENTS` accepted updates is recorded as `FAILED`, never
finalized. Keep one private key per client host and never mount private keys
into the coordinator. In production, the coordinator verifies every signed
registration and request against the current active client record in the
shared PostgreSQL database while holding a row-level shared lock. API
suspension, revocation, key rotation, or key expiry therefore takes effect on
the next authorization check; database errors fail closed. Rotation sets the
new key to `PENDING`; activate it administratively, then re-register using the
new client-side key. The coordinator replaces its cached key only after that
proof is verified. A coordinator restart restores the current database key and
still checks live lifecycle state. The on-chain registry does not store key
versions; it remains an audit/contract gate, not the source of live signature
authorization.

Production coordinator admission requires a verified ZKP before storage,
aggregation, or blockchain submission. Do not treat a stored proof’s validity
field as verification; only the configured dedicated verifier may set it.

## TLS / transport security

See [DEPLOYMENT.md § 4](../DEPLOYMENT.md#4-tls-configuration) for the full TLS
setup guide.  Quick reference:

| Variable | Component | Purpose |
| --- | --- | --- |
| `COORDINATOR_TLS_CERT` | coordinator | Path to PEM server certificate |
| `COORDINATOR_TLS_KEY` | coordinator | Path to PEM private key |
| `FL_CA_BUNDLE` | client | CA bundle for coordinator certificate verification |
| `COORDINATOR_CA_BUNDLE` | client | Legacy alias for `FL_CA_BUNDLE` |
| `ENVIRONMENT` | client | Set to `production` to refuse non-loopback `http://` URLs |

`ENVIRONMENT=production` causes the client agent to raise a `ValueError` at
startup if the coordinator URL is a non-loopback `http://` address.  Loopback
addresses (`127.x`, `::1`, `localhost`) are always permitted.

## Enrollment allowlist

`COORDINATOR_ENROLLMENT_ALLOWLIST` is a JSON object mapping client IDs to their
base64-encoded Ed25519 public keys.  Example:

```json
{
  "client-a": "base64encodedPublicKeyA==",
  "client-b": "base64encodedPublicKeyB=="
}
```

Set `COORDINATOR_ENROLLMENT_ALLOWLIST` or
`COORDINATOR_ENROLLMENT_ALLOWLIST_FILE` on the coordinator. Published Compose
uses `COORDINATOR_ALLOWLIST_FILE` as a host path and mounts the public-only JSON
file read-only. Only listed clients with matching signed proof of possession
may register. `COORDINATOR_INSECURE_DEV_AUTH=true` bypasses this check; use
only in disposable development environments.

## Quorum and abort behaviour

If the number of live clients drops below `FL_MIN_CLIENTS` during a round, the
coordinator records the round as `FAILED` and aborts the federation.

- Abort is logged at `ERROR` level with the reason.
- The coordinator process exits with code `1`.
- Rounds completed before the abort are preserved in the round history.

## Artifact size limit

The coordinator HTTP server enforces `COORDINATOR_MAX_BODY_BYTES` (default
`134217728` bytes / 128 MB) to accommodate full Ultralytics YOLOv8n state_dict
updates while bounding untrusted payloads. The FastAPI control-plane API
continues to enforce `MAX_BODY_BYTES = 1_048_576` (1 MB) for metadata routes.

## Real Ultralytics YOLO Evaluation & Metrics

TrustFL uses genuine Ultralytics YOLO (`YOLODetector`, alias `YOLOModelWrapper`)
for local object-detection training and validation:

- **Local training**: Each client trains its local YOLO model on its private
  dataset partition and reports `train_loss`, `box_loss`, `cls_loss`, `dfl_loss`,
  and `samples_trained`.
- **Federated aggregation**: The coordinator aggregates compatible client
  `state_dict` float tensors via weighted `FedAvg` and rejects incompatible
  architectures, shape mismatches, and non-finite (`NaN`/`Inf`) tensors.
- **Evaluation**: Clients evaluate against held-out validation splits using
  Ultralytics' validator, reporting genuine `map50`, `map50_95`, `precision`,
  `recall`, and `val_loss` (if available; unavailable metrics remain `None`
  rather than being coerced to `0.0`).
