import { ethers } from "ethers";

const rpcUrl = process.env.SEPOLIA_RPC_URL || process.env.HARDHAT_RPC_URL || "http://127.0.0.1:8545";
const registryAddress = process.env.ROUND_REGISTRY_ADDRESS;

if (!registryAddress) {
  console.error("FAIL: ROUND_REGISTRY_ADDRESS is required");
  process.exit(1);
}

const ABI = [
  "function paused() view returns (bool)",
  "function DEFAULT_ADMIN_ROLE() view returns (bytes32)",
  "function COORDINATOR_ROLE() view returns (bytes32)",
];

async function main() {
  const provider = new ethers.JsonRpcProvider(rpcUrl);
  const code = await provider.getCode(registryAddress);
  if (!code || code === "0x") {
    console.error(`FAIL: no contract bytecode at ${registryAddress}`);
    process.exit(1);
  }
  const contract = new ethers.Contract(registryAddress, ABI, provider);
  const paused = await contract.paused();
  const adminRole = await contract.DEFAULT_ADMIN_ROLE();
  const coordRole = await contract.COORDINATOR_ROLE();
  console.log(
    JSON.stringify({ status: "OK", address: registryAddress, paused, adminRole, coordRole })
  );
}

main().catch((err) => {
  console.error("FAIL:", err);
  process.exit(1);
});
