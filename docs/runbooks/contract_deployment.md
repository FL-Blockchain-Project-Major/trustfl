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
