import { expect } from "chai";
import hre from "hardhat";

const { ethers } = await hre.network.connect();

describe("TrainingRoundRegistry Hardening (Pausable, Handover, Fuzz/Invariants)", function () {
    let roundRegistry;
    let admin, coordinator, newAdmin, other;

    const H1 = ethers.keccak256(ethers.toUtf8Bytes("m1"));
    const H2 = ethers.keccak256(ethers.toUtf8Bytes("m2"));
    const ROOT = ethers.keccak256(ethers.toUtf8Bytes("root"));

    beforeEach(async function () {
        [admin, coordinator, newAdmin, other] = await ethers.getSigners();
        const RoundRegistry = await ethers.getContractFactory("TrainingRoundRegistry");
        roundRegistry = await RoundRegistry.deploy();
        await roundRegistry.grantRole(await roundRegistry.COORDINATOR_ROLE(), coordinator.address);
    });

    it("Admin-only pause/unpause blocks and restores round mutations", async function () {
        await expect(roundRegistry.connect(other).pause()).to.be.revertedWithCustomError(
            roundRegistry,
            "AccessControlUnauthorizedAccount"
        );
        await roundRegistry.connect(admin).pause();
        await expect(
            roundRegistry.connect(coordinator).createRound(1, H1)
        ).to.be.revertedWithCustomError(roundRegistry, "EnforcedPause");

        await roundRegistry.connect(admin).unpause();
        await roundRegistry.connect(coordinator).createRound(1, H1);
        expect((await roundRegistry.getRound(1)).status).to.equal(1n);
    });

    it("Two-step admin handover transfers DEFAULT_ADMIN_ROLE safely", async function () {
        await roundRegistry.connect(admin).proposeAdmin(newAdmin.address);
        await expect(
            roundRegistry.connect(other).acceptAdmin(admin.address)
        ).to.be.revertedWith("RoundRegistry: caller is not pending admin");

        await roundRegistry.connect(newAdmin).acceptAdmin(admin.address);
        const adminRole = await roundRegistry.DEFAULT_ADMIN_ROLE();
        expect(await roundRegistry.hasRole(adminRole, newAdmin.address)).to.be.true;
        expect(await roundRegistry.hasRole(adminRole, admin.address)).to.be.false;
    });

    it("Fuzz/Invariant: randomized round transitions preserve monotonic status and access control", async function () {
        let seed = 42;
        const nextRand = () => {
            seed = (seed * 1664525 + 1013904223) % 4294967296;
            return seed;
        };
        const expectedStatus = new Map();
        for (let step = 0; step < 50; step++) {
            const roundId = (nextRand() % 5) + 1;
            const op = nextRand() % 4;
            const cur = expectedStatus.get(roundId) ?? 0n;

            if (op === 0) {
                if (cur === 0n) {
                    await roundRegistry.connect(coordinator).createRound(roundId, H1);
                    expectedStatus.set(roundId, 1n);
                } else {
                    await expect(
                        roundRegistry.connect(coordinator).createRound(roundId, H1)
                    ).to.be.revertedWith("RoundRegistry: round already exists");
                }
            } else if (op === 1) {
                if (cur === 1n) {
                    await roundRegistry.connect(coordinator).activateRound(roundId);
                    expectedStatus.set(roundId, 2n);
                } else {
                    await expect(
                        roundRegistry.connect(coordinator).activateRound(roundId)
                    ).to.be.revertedWith("RoundRegistry: invalid status for activation");
                }
            } else if (op === 2) {
                if (cur === 2n) {
                    await roundRegistry.connect(coordinator).finalizeRound(roundId, H2, ROOT);
                    expectedStatus.set(roundId, 3n);
                } else {
                    await expect(
                        roundRegistry.connect(coordinator).finalizeRound(roundId, H2, ROOT)
                    ).to.be.revertedWith("RoundRegistry: invalid status for finalization");
                }
            } else {
                await expect(
                    roundRegistry.connect(other).activateRound(roundId)
                ).to.be.revertedWithCustomError(roundRegistry, "AccessControlUnauthorizedAccount");
            }
            const onChain = await roundRegistry.getRound(roundId);
            expect(onChain.status).to.equal(expectedStatus.get(roundId) ?? 0n);
        }
    });
});
