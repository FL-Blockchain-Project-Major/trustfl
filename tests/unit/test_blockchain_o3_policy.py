from packages.blockchain.trustfl_blockchain.tx_policy import (
    apply_gas_buffer,
    compute_eip1559_fees,
    detect_reorg,
    is_deterministic_revert,
)


def test_gas_buffer_and_eip1559_fee_cap():
    assert apply_gas_buffer(100_000, buffer_pct=20) == 120_000
    prio, max_fee = compute_eip1559_fees(base_fee_wei=50_000, priority_fee_wei=2_000, max_fee_cap_wei=80_000)
    assert prio == 2_000
    assert max_fee == 80_000


def test_deterministic_revert_and_reorg_detection():
    assert is_deterministic_revert("execution reverted: Unauthorized") is True
    assert is_deterministic_revert("connection timed out") is False
    assert detect_reorg("0xabc", "0xdef") is True
    assert detect_reorg("0xabc", "0xabc") is False
