import toolbox from "@nomicfoundation/hardhat-toolbox-mocha-ethers";
import { definePlugin } from "hardhat/plugins";

const sortArtifactsPlugin = definePlugin({
  id: "sort-artifacts",
  hookHandlers: {
    solidity: async () => ({
      default: async () => ({
        async processArtifactsAfterSuccessfulBuild(_context, artifactPaths) {
          if (Array.isArray(artifactPaths)) {
            artifactPaths.sort();
          }
        },
      }),
    }),
  },
});

export default {
  solidity: "0.8.20",
  networks: {
    localhost: {
      type: "http",
      url: process.env.HARDHAT_RPC_URL ?? "http://127.0.0.1:8545",
    },
    ...(process.env.SEPOLIA_RPC_URL
      ? {
          sepolia: {
            type: "http",
            url: process.env.SEPOLIA_RPC_URL,
            accounts: process.env.DEPLOYER_PRIVATE_KEY ? [process.env.DEPLOYER_PRIVATE_KEY] : [],
          },
        }
      : {}),
  },
  plugins: [sortArtifactsPlugin, toolbox],
  paths: {
    artifacts: "./artifacts",
    cache: "./cache",
    sources: "./contracts",
    tests: "./test",
  },
};

