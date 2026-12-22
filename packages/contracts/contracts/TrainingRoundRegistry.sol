// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "@openzeppelin/contracts/access/AccessControl.sol";
import "@openzeppelin/contracts/utils/Pausable.sol";

contract TrainingRoundRegistry is AccessControl, Pausable {
    bytes32 public constant COORDINATOR_ROLE = keccak256("COORDINATOR_ROLE");

    enum RoundStatus { None, Created, Active, Finalized }

    struct TrainingRound {
        // Input is immutable provenance for this round; output and merkleRoot
        // are populated only after aggregation/finalization.
        bytes32 inputModelHash;
        bytes32 outputModelHash;
        bytes32 merkleRoot;
        RoundStatus status;
    }

    mapping(uint256 => TrainingRound) private _rounds;
    address public pendingAdmin;

    event RoundCreated(uint256 indexed roundId, bytes32 globalModelHash);
    event RoundActivated(uint256 indexed roundId);
    event RoundFinalized(uint256 indexed roundId, bytes32 newGlobalModelHash, bytes32 merkleRoot);
    event AdminHandoverProposed(address indexed currentAdmin, address indexed pendingAdmin);
    event AdminHandoverAccepted(address indexed previousAdmin, address indexed newAdmin);

    constructor() {
        _grantRole(DEFAULT_ADMIN_ROLE, msg.sender);
    }

    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }

    function proposeAdmin(address newAdmin) external onlyRole(DEFAULT_ADMIN_ROLE) {
        require(newAdmin != address(0), "RoundRegistry: zero address");
        pendingAdmin = newAdmin;
        emit AdminHandoverProposed(msg.sender, newAdmin);
    }

    function acceptAdmin(address previousAdmin) external {
        require(msg.sender == pendingAdmin, "RoundRegistry: caller is not pending admin");
        require(hasRole(DEFAULT_ADMIN_ROLE, previousAdmin), "RoundRegistry: invalid previous admin");
        pendingAdmin = address(0);
        _grantRole(DEFAULT_ADMIN_ROLE, msg.sender);
        _revokeRole(DEFAULT_ADMIN_ROLE, previousAdmin);
        emit AdminHandoverAccepted(previousAdmin, msg.sender);
    }

    function createRound(uint256 roundId, bytes32 globalModelHash) external onlyRole(COORDINATOR_ROLE) whenNotPaused {
        require(_rounds[roundId].status == RoundStatus.None, "RoundRegistry: round already exists");

        _rounds[roundId] = TrainingRound({
            inputModelHash: globalModelHash,
            outputModelHash: bytes32(0),
            merkleRoot: bytes32(0),
            status: RoundStatus.Created
        });

        emit RoundCreated(roundId, globalModelHash);
    }

    function activateRound(uint256 roundId) external onlyRole(COORDINATOR_ROLE) whenNotPaused {
        require(_rounds[roundId].status == RoundStatus.Created, "RoundRegistry: invalid status for activation");
        _rounds[roundId].status = RoundStatus.Active;
        emit RoundActivated(roundId);
    }

    function finalizeRound(
        uint256 roundId,
        bytes32 newGlobalModelHash,
        bytes32 merkleRoot
    ) external onlyRole(COORDINATOR_ROLE) whenNotPaused {
        require(_rounds[roundId].status == RoundStatus.Active, "RoundRegistry: invalid status for finalization");
        require(merkleRoot != bytes32(0), "RoundRegistry: empty merkle root");
        _rounds[roundId].status = RoundStatus.Finalized;
        _rounds[roundId].outputModelHash = newGlobalModelHash;
        _rounds[roundId].merkleRoot = merkleRoot;
        emit RoundFinalized(roundId, newGlobalModelHash, merkleRoot);
    }

    function getRound(uint256 roundId) external view returns (TrainingRound memory) {
        return _rounds[roundId];
    }

    function getRoundMerkleRoot(uint256 roundId) external view returns (bytes32) {
        return _rounds[roundId].merkleRoot;
    }

    function isRoundActive(uint256 roundId) external view returns (bool) {
        return _rounds[roundId].status == RoundStatus.Active;
    }
}
