# Smart Contract Deployment Runbook (Sepolia / Production)

## Prerequisites (BLOCKED-ON-HUMAN)
1. **External smart contract audit** completed and signed off before mainnet/production deployment.
2. **Multisig signer addresses** configured for `DEFAULT_ADMIN_ROLE` handover (`proposeAdmin` -> `acceptAdmin`).
3. Set environment variables locally (never commit values to Git):
   - `SEPOLIA_RPC_URL`
   - `DEPLOYER_PRIVATE_KEY`

## Deployment Steps
1. Compile and run all contract tests:
   ```bash
   npm --prefix packages/contracts test
   ```
2. Deploy to Sepolia (when ready):
   ```bash
   npx --prefix packages/contracts hardhat run scripts/deploy.js --network sepolia
   ```
3. Verify post-deploy state (roles, paused=false, bytecode):
   ```bash
   ROUND_REGISTRY_ADDRESS=<addr> SEPOLIA_RPC_URL="$SEPOLIA_RPC_URL" node packages/contracts/scripts/verify-deploy.js
   ```
4. Transfer `DEFAULT_ADMIN_ROLE` to the multisig via two-step handover (`proposeAdmin(multisig)` then `acceptAdmin(deployer)` from the multisig).

## Idempotency / Re-run Guard
`scripts/deploy.js` checks `scripts/lib/deploymentGuard.js` before deploying:
- If `deployments/<network>/contracts.json` exists, its `chainId` matches the connected network, and all three contracts (`ClientRegistry`, `TrainingRoundRegistry`, `UpdateRegistry`) have non-empty bytecode (`provider.getCode`), it logs the live addresses and **exits 0 without deploying**.
- If the manifest is missing, lacks `chainId`, targets a different `chainId`, or any contract has empty code (for example after a local Hardhat chain reset), it deploys normally and writes `chainId` into `contracts.json`.
- To deliberately deploy fresh contracts over a live deployment, pass `FORCE_REDEPLOY=true` (it logs a loud warning).
- Older manifests created before `chainId` was recorded do not trigger a skip until regenerated or backfilled with `chainId`.
