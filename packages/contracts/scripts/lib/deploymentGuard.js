import fs from "fs";

export const REQUIRED_CONTRACTS = [
  "ClientRegistry",
  "TrainingRoundRegistry",
  "UpdateRegistry",
];

/**
 * Decide whether deploy.js should deploy fresh contracts or skip because a
 * live deployment already exists for the target network and chain ID.
 *
 * Returns: { shouldDeploy: boolean, reason: string, addresses?: Record<string, string> }
 */
export async function evaluateDeploymentGuard({
  manifestPath,
  provider,
  forceRedeploy = false,
  requiredContracts = REQUIRED_CONTRACTS,
}) {
  if (forceRedeploy) {
    return { shouldDeploy: true, reason: "force_redeploy" };
  }

  if (!manifestPath || !fs.existsSync(manifestPath)) {
    return { shouldDeploy: true, reason: "manifest_missing" };
  }

  let manifest;
  try {
    manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  } catch (err) {
    return { shouldDeploy: true, reason: `manifest_unreadable: ${err.message}` };
  }

  const network = await provider.getNetwork();
  const currentChainId = BigInt(network.chainId);

  if (manifest.chainId === undefined || manifest.chainId === null) {
    return { shouldDeploy: true, reason: "manifest_missing_chain_id" };
  }

  let manifestChainId;
  try {
    manifestChainId = BigInt(manifest.chainId);
  } catch {
    return { shouldDeploy: true, reason: "manifest_invalid_chain_id" };
  }

  if (manifestChainId !== currentChainId) {
    return {
      shouldDeploy: true,
      reason: `chain_id_mismatch (manifest=${manifestChainId}, current=${currentChainId})`,
    };
  }

  const contracts = manifest.contracts ?? {};
  const addresses = {};
  for (const name of requiredContracts) {
    const addr = contracts[name]?.address;
    if (!addr || typeof addr !== "string") {
      return { shouldDeploy: true, reason: `missing_contract_entry:${name}` };
    }
    const code = await provider.getCode(addr);
    if (!code || code === "0x") {
      return { shouldDeploy: true, reason: `empty_code:${name}@${addr}` };
    }
    addresses[name] = addr;
  }

  return {
    shouldDeploy: false,
    reason: "live_deployment_exists",
    chainId: Number(currentChainId),
    addresses,
  };
}
