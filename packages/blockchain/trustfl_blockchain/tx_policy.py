from __future__ import annotations

import os
from dataclasses import dataclass, field

_REVERT_MARKERS = (
    "execution reverted",
    "revert",
    "invalid opcode",
    "out of gas",
    "insufficient funds",
)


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
    lowered = (error_message or "").lower()
    return any(marker in lowered for marker in _REVERT_MARKERS)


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

    Currently enforced: gas buffer on the estimated gas, and no retry of
    deterministic reverts. compute_eip1559_fees / detect_reorg are helpers that
    are not yet called from the send path.
    """

    gas_buffer_pct: int = field(default_factory=lambda: _env_int("BLOCKCHAIN_GAS_BUFFER_PCT", 20))

    def buffered_gas(self, estimated_gas: int) -> int:
        return apply_gas_buffer(estimated_gas, self.gas_buffer_pct)

    def should_retry(self, error_message: str) -> bool:
        return not is_deterministic_revert(error_message)
