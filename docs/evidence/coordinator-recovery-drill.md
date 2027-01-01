# Coordinator Crash-and-Recover Drill Evidence

Recorded from the operator's real local Compose run on a laptop (8 GB RAM, Ubuntu, Docker Desktop).

## 1. Crash-and-Recover Drill (Passed After Fixes)

- **Scenario:** Killed the coordinator mid-round 2 with `docker kill`, restarted the coordinator, then restarted the 3 clients.
- **Outcome:**
  - Lease fencing token incremented from `1` to `2`.
  - Round 2 finalized with all client updates aggregated.
  - `scripts/verify_round.py` reported `OK`.
- **Bug uncovered and already fixed in `main` (commit `7ba57fb`):** `persistence.restore_state()` previously inspected only the highest-numbered round for `global_model_artifact_id`, forgetting the previous round's aggregate while a new round was still collecting.

## 2. Deployer Re-run Trap (Found During Drill)

- **Observation:** Running `docker compose up -d coordinator` and `docker compose start ...` re-ran the exited `contract-deployer` container because `coordinator` and clients transitively `depends_on` it.
- **Impact:** `packages/contracts/scripts/deploy.js` previously had no "already deployed" guard, so it deployed fresh empty contracts onto the same local chain. The database still recorded round 2 as active while the new contracts had no record of round 2, causing every `submitUpdate` call to revert with `UpdateRegistry: stale or invalid round`.
- **Retry loop symptom:** The coordinator retried the same failing deterministic revert indefinitely (58 reverts observed in one run).
- **Hardening applied in this PR:**
  - **WS2:** `packages/contracts/scripts/lib/deploymentGuard.js` skips redeployment when the manifest matches `chainId` and all three contracts have live bytecode (`FORCE_REDEPLOY=true` overrides).
  - **WS3:** Permanent contract reverts retry at most once, mark the outbox row `FAILED`, emit `trustfl_chain_permanent_failures_total`, and trigger `TrustFLChainPermanentFailure`; startup reconciliation (`COORDINATOR_CHAIN_RECONCILE=strict`) fails fast on DB/chain mismatch.

## 3. Client Outage Exit (Found During Drill)

- **Observation:** During coordinator downtime, clients exited after 3 HTTP retries, and Compose client services had `restart: "no"`, requiring manual restarts.
- **Hardening applied in this PR (WS4):** Bounded outage-tolerance retry loop (`FL_COORDINATOR_OUTAGE_TOLERANCE_SECONDS`, default `600`, `0` for legacy behavior) with re-registration and cached training reuse, plus `restart: "on-failure:3"` on Compose client services. Not yet re-run as a live Compose drill.
