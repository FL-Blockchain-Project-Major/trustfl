import fs from "fs";
import os from "os";
import path from "path";
import { expect } from "chai";
import { evaluateDeploymentGuard } from "../scripts/lib/deploymentGuard.js";

function writeManifest(filePath, chainId, addresses) {
  const contracts = {};
  for (const [name, address] of Object.entries(addresses)) {
    contracts[name] = { address, abi: [] };
  }
  fs.writeFileSync(
    filePath,
    JSON.stringify({ network: "localhost", chainId, contracts }, null, 2)
  );
}

function fakeProvider(chainId, codeByAddress) {
  return {
    async getNetwork() {
      return { chainId: BigInt(chainId), name: "localhost" };
    },
    async getCode(address) {
      return codeByAddress[address] ?? "0x";
    },
  };
}

describe("deploymentGuard (safe re-run of scripts/deploy.js)", function () {
  let tmpDir;
  let manifestPath;
  const addresses = {
    ClientRegistry: "0x0000000000000000000000000000000000000001",
    TrainingRoundRegistry: "0x0000000000000000000000000000000000000002",
    UpdateRegistry: "0x0000000000000000000000000000000000000003",
  };
  const liveCodes = {
    [addresses.ClientRegistry]: "0x6080604052",
    [addresses.TrainingRoundRegistry]: "0x6080604052",
    [addresses.UpdateRegistry]: "0x6080604052",
  };

  beforeEach(function () {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "trustfl-deploy-guard-"));
    manifestPath = path.join(tmpDir, "contracts.json");
  });

  afterEach(function () {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  it("skips deployment when manifest matches chainId and all three contracts have code", async function () {
    writeManifest(manifestPath, 31337, addresses);
    const result = await evaluateDeploymentGuard({
      manifestPath,
      provider: fakeProvider(31337, liveCodes),
    });
    expect(result.shouldDeploy).to.equal(false);
    expect(result.reason).to.equal("live_deployment_exists");
    expect(result.addresses).to.deep.equal(addresses);
  });

  it("deploys when manifest is missing", async function () {
    const result = await evaluateDeploymentGuard({
      manifestPath,
      provider: fakeProvider(31337, liveCodes),
    });
    expect(result.shouldDeploy).to.equal(true);
    expect(result.reason).to.equal("manifest_missing");
  });

  it("deploys when the chain was reset (any contract has empty bytecode)", async function () {
    writeManifest(manifestPath, 31337, addresses);
    const partialCodes = { ...liveCodes, [addresses.UpdateRegistry]: "0x" };
    const result = await evaluateDeploymentGuard({
      manifestPath,
      provider: fakeProvider(31337, partialCodes),
    });
    expect(result.shouldDeploy).to.equal(true);
    expect(result.reason).to.include("empty_code:UpdateRegistry");
  });

  it("deploys when chainId differs", async function () {
    writeManifest(manifestPath, 31337, addresses);
    const result = await evaluateDeploymentGuard({
      manifestPath,
      provider: fakeProvider(11155111, liveCodes),
    });
    expect(result.shouldDeploy).to.equal(true);
    expect(result.reason).to.include("chain_id_mismatch");
  });

  it("deploys when FORCE_REDEPLOY override is true even if all contracts are live", async function () {
    writeManifest(manifestPath, 31337, addresses);
    const result = await evaluateDeploymentGuard({
      manifestPath,
      provider: fakeProvider(31337, liveCodes),
      forceRedeploy: true,
    });
    expect(result.shouldDeploy).to.equal(true);
    expect(result.reason).to.equal("force_redeploy");
  });

  it("deploys when legacy manifest has no chainId field", async function () {
    fs.writeFileSync(
      manifestPath,
      JSON.stringify({
        network: "localhost",
        contracts: {
          ClientRegistry: { address: addresses.ClientRegistry, abi: [] },
          TrainingRoundRegistry: { address: addresses.TrainingRoundRegistry, abi: [] },
          UpdateRegistry: { address: addresses.UpdateRegistry, abi: [] },
        },
      })
    );
    const result = await evaluateDeploymentGuard({
      manifestPath,
      provider: fakeProvider(31337, liveCodes),
    });
    expect(result.shouldDeploy).to.equal(true);
    expect(result.reason).to.equal("manifest_missing_chain_id");
  });
});
