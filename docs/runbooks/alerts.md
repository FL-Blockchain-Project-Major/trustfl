# TrustFL Alert Runbooks

## StalledRound
- **Cause**: Round remained in `AGGREGATING` or `COMMITTING` beyond SLA.
- **Action**: Inspect coordinator logs, verify client quorum, and follow `docs/runbooks/stuck_round.md`.

## CoordinatorLeaseLoss
- **Cause**: Coordinator failed to renew `coordinator_leases` row before TTL expiry.
- **Action**: Check Postgres connectivity and fencing token; standby coordinator will take over.

## BlockchainOutboxBacklog / FailedTransactions
- **Cause**: Pending or dead-lettered transactions in `blockchain_outbox`.
- **Action**: Inspect `GET /blockchain/transactions`, verify RPC health, and retry via `POST /blockchain/transactions/{tx_id}/retry`.

## TrustFLChainPermanentFailure
- **Cause**: A deterministic contract revert (e.g., `execution reverted`, `stale or invalid round`) occurred twice on a coordinator chain call (`trustfl_chain_permanent_failures_total{function=...}`). Automatic retries have stopped and the outbox event is marked `FAILED`.
- **Action**: Inspect the `function` label and the stored `last_error` in `blockchain_outbox`. Verify that `BLOCKCHAIN_CONTRACTS_JSON` and `BLOCKCHAIN_RPC_URL` point at the expected deployed contracts (and that the chain was not reset or redeployed). Follow `docs/runbooks/outbox_drain_replay.md` before manually resetting any `FAILED` outbox row.

## ChainRPCUnavailable
- **Cause**: Ethereum RPC endpoint unreachable or timing out.
- **Action**: Verify `BLOCKCHAIN_RPC_URL` / `SEPOLIA_RPC_URL` health and failover RPC provider.

## HashMismatchOnCoordinatorStart
- **Cause**: `verify_vkey_sha256` failed at coordinator startup (`TRUSTFL_ZKP_VKEY_SHA256` mismatch).
- **Action**: Do not bypass. Verify `verification_key.json` integrity against the published ceremony transcript.
