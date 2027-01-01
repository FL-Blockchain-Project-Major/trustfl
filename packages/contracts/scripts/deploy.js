import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import hre from "hardhat";
import { evaluateDeploymentGuard } from "./lib/deploymentGuard.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

async function main() {
  const { ethers } = await hre.network.create();
  const network = await ethers.provider.getNetwork();
  const networkName = network.name === "unknown" ? "localhost" : network.name;
  const deployDir = path.join(__dirname, "..", "deployments", networkName);
  const outPath = path.join(deployDir, "contracts.json");
  const forceRedeploy = String(process.env.FORCE_REDEPLOY || "").toLowerCase() === "true";

  const decision = await evaluateDeploymentGuard({
    manifestPath: outPath,
    provider: ethers.provider,
    forceRedeploy,
  });

  if (!decision.shouldDeploy) {
    console.log(
      `Existing live deployment detected for network=${networkName} (chainId=${decision.chainId}); skipping redeploy:`
    );
    for (const [name, addr] of Object.entries(decision.addresses)) {
      console.log(`  - ${name}: ${addr}`);
    }
    console.log("Set FORCE_REDEPLOY=true to explicitly override and deploy fresh contracts.");
    return JSON.parse(fs.readFileSync(outPath, "utf8"));
  }

  if (decision.reason === "force_redeploy") {
    console.warn(
      `WARNING: FORCE_REDEPLOY=true is set; deploying fresh contracts on network=${networkName} (chainId=${network.chainId}) and overwriting any existing manifest.`
    );
  } else {
    console.log(
      `Proceeding with deployment on network=${networkName} (chainId=${network.chainId}, reason=${decision.reason}).`
    );
  }

  const [deployer] = await ethers.getSigners();
  console.log("Deploying contracts with account:", deployer.address);

  // 1. ClientRegistry
  const ClientRegistry = await ethers.getContractFactory("ClientRegistry");
  const clientRegistry = await ClientRegistry.deploy();
  await clientRegistry.waitForDeployment();
  const clientRegistryAddr = await clientRegistry.getAddress();
  console.log("ClientRegistry deployed to:", clientRegistryAddr);

  // 2. TrainingRoundRegistry
  const TrainingRoundRegistry = await ethers.getContractFactory("TrainingRoundRegistry");
  const roundRegistry = await TrainingRoundRegistry.deploy();
  await roundRegistry.waitForDeployment();
  const roundRegistryAddr = await roundRegistry.getAddress();
  console.log("TrainingRoundRegistry deployed to:", roundRegistryAddr);

  // 3. UpdateRegistry
  const UpdateRegistry = await ethers.getContractFactory("UpdateRegistry");
  const updateRegistry = await UpdateRegistry.deploy(clientRegistryAddr, roundRegistryAddr);
  await updateRegistry.waitForDeployment();
  const updateRegistryAddr = await updateRegistry.getAddress();
  console.log("UpdateRegistry deployed to:", updateRegistryAddr);

  // --- Grant Roles ---
  const COORDINATOR_ROLE = ethers.id("COORDINATOR_ROLE");
  await clientRegistry.grantRole(COORDINATOR_ROLE, deployer.address);
  await roundRegistry.grantRole(COORDINATOR_ROLE, deployer.address);
  await updateRegistry.grantRole(COORDINATOR_ROLE, deployer.address);
  console.log("Granted COORDINATOR_ROLE to deployer");

  // --- Generate deployment artifacts ---
  fs.mkdirSync(deployDir, { recursive: true });

  // Extract ABI using hardhat artifacts
  const clientRegistryArtifact = await hre.artifacts.readArtifact("ClientRegistry");
  const roundRegistryArtifact = await hre.artifacts.readArtifact("TrainingRoundRegistry");
  const updateRegistryArtifact = await hre.artifacts.readArtifact("UpdateRegistry");

  const deployment = {
    network: networkName,
    chainId: Number(network.chainId),
    deployedAt: new Date().toISOString(),
    contracts: {
      ClientRegistry:         { address: clientRegistryAddr,   abi: clientRegistryArtifact.abi },
      TrainingRoundRegistry:  { address: roundRegistryAddr,    abi: roundRegistryArtifact.abi },
      UpdateRegistry:         { address: updateRegistryAddr,   abi: updateRegistryArtifact.abi },
    },
  };

  fs.writeFileSync(outPath, JSON.stringify(deployment, null, 2));
  console.log(`\nDeployment artifacts saved to: deployments/${networkName}/contracts.json`);

  return deployment;
}

main()
  .then(() => process.exit(0))
  .catch((err) => { console.error(err); process.exit(1); });
