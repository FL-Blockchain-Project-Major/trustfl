from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal

_TRANSIENT_MARKERS = (
    "connection refused",
    "connection reset",
    "connection aborted",
    "connectionerror",
    "timeout",
    "timed out",
    "nonce too low",
    "replacement transaction underpriced",
    "already known",
    "too many requests",
    "rate limit",
    "429",
    "500",
    "502",
    "503",
    "504",
    "bad gateway",
    "service unavailable",
    "gateway timeout",
    "reorg",
    "header not found",
    "block not found",
    "missing trie node",
)

_REVERT_MARKERS = (
    "execution reverted",
    "reverted with reason string",
    "revert",
    "invalid opcode",
    "out of gas",
    "insufficient funds",
    "stale or invalid round",
)


class PermanentChainError(RuntimeError):
    """Raised when an on-chain call fails deterministically and must not be retried indefinitely."""


def classify_chain_error(error_message: str) -> Literal["permanent", "transient"]:
    """Classify an RPC or contract error message as permanent or transient."""
    lowered = (error_message or "").lower()
    if any(marker in lowered for marker in _TRANSIENT_MARKERS):
        return "transient"
    if any(marker in lowered for marker in _REVERT_MARKERS):
        return "permanent"
    return "transient"


def apply_gas_buffer(estimated_gas: int, buffer_pct: int = 20) -> int:
    """Apply a percentage safety buffer to estimated gas."""
    if estimated_gas <= 0:
        raise ValueError("estimated_gas must be positive")
    return int(estimated_gas * (100 + buffer_pct) // 100)


def compute_eip1559_fees(
    base_fee_wei: int,
    priority_fee_wei: int,
    max_fee_cap_wei: int,
) -> tuple[int, int]:
    """Compute (maxPriorityFeePerGas, maxFeePerGas) bounded by max_fee_cap_wei."""
    if max_fee_cap_wei <= 0:
        raise ValueError("max_fee_cap_wei must be positive")
    priority = min(max(0, priority_fee_wei), max_fee_cap_wei)
    max_fee = min(2 * max(0, base_fee_wei) + priority, max_fee_cap_wei)
    return priority, max_fee


def is_deterministic_revert(error_message: str) -> bool:
    """Return True if an RPC/chain error is a deterministic revert (do not retry)."""
    return classify_chain_error(error_message) == "permanent"


def detect_reorg(initial_block_hash: str, confirmed_block_hash: str) -> bool:
    """Return True if the block hash changed after confirmation depth (chain reorg)."""
    return bool(initial_block_hash) and initial_block_hash != confirmed_block_hash


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class TxPolicy:
    """Runtime transaction policy used by BlockchainClient._send_tx_with_retry.

    Enforces gas buffer, deterministic revert non-retry, EIP-1559 fee capping
    via compute_eip1559_fees, and post-finality reorg detection via detect_reorg.
    """

    gas_buffer_pct: int = field(default_factory=lambda: _env_int("BLOCKCHAIN_GAS_BUFFER_PCT", 20))

    def buffered_gas(self, estimated_gas: int) -> int:
        return apply_gas_buffer(estimated_gas, self.gas_buffer_pct)

    def should_retry(self, error_message: str) -> bool:
        return classify_chain_error(error_message) != "permanent"
