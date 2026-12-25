from __future__ import annotations

import threading
from types import SimpleNamespace

from packages.blockchain.trustfl_blockchain.client import BlockchainClient
from packages.blockchain.trustfl_blockchain.tx_policy import TxPolicy


class _FakeBytes(bytes):
    def hex(self) -> str:
        return "0x" + super().hex()


class _FakeContractFunc:
    def __init__(self, capture: list[dict]):
        self._capture = capture

    def build_transaction(self, tx: dict) -> dict:
        out = {**tx, "gas": 100_000}
        self._capture.append(out)
        return out


class _StubClient(BlockchainClient):
    """Minimal stub-w3 BlockchainClient to exercise _send_tx_with_retry without external RPC."""

    def __init__(self, *, base_fee: int | None, priority_fee: int, reorg_once: bool = False):
        self.tx_policy = TxPolicy()
        self.max_retries = 2
        self._tx_lock = threading.Lock()
        self._nonce_lock = threading.Lock()
        self._next_nonce = 0
        self._pending_transactions = {}
        self.recorded: list[tuple] = []
        self.reconciled = 0
        self._reorg_once = reorg_once
        self._block_reads = 0
        self.sent_txs: list[dict] = []

        class _Eth:
            def __init__(inner):
                inner.max_priority_fee = priority_fee

            def get_transaction_count(inner, *_a):
                return 0

            def get_block(inner, block_id):
                if block_id == "latest":
                    return {"baseFeePerGas": base_fee} if base_fee is not None else {}
                self._block_reads += 1
                if self._reorg_once and self._block_reads == 1:
                    return {"hash": _FakeBytes(b"\x22" * 32)}
                return {"hash": _FakeBytes(b"\x11" * 32)}

            def send_raw_transaction(inner, _raw):
                return _FakeBytes(b"\xaa" * 32)

            def wait_for_transaction_receipt(inner, _tx_hash, timeout=60):
                del timeout
                return SimpleNamespace(
                    status=1,
                    blockNumber=5,
                    blockHash=_FakeBytes(b"\x11" * 32),
                )

            def get_transaction_receipt(inner, _tx_hash):
                return SimpleNamespace(status=1)

        class _Account:
            address = "0x0000000000000000000000000000000000000001"

            def sign_transaction(inner, tx: dict):
                self.sent_txs.append(dict(tx))
                return SimpleNamespace(raw_transaction=b"\x01")

        self.w3 = SimpleNamespace(eth=_Eth())
        self.account = _Account()

    def _wait_for_finality(self, _receipt):
        return None

    def reconcile_pending(self):
        self.reconciled += 1

    def _record_transaction(self, *args):
        self.recorded.append(args)


def test_send_tx_with_retry_eip1559_fee_cap(monkeypatch):
    monkeypatch.setenv("BLOCKCHAIN_MAX_FEE_GWEI", "50")
    client = _StubClient(base_fee=80 * 10**9, priority_fee=10 * 10**9)
    ok = client._send_tx_with_retry(
        _FakeContractFunc([]),
        "test",
        contract_name="Registry",
        function_name="finalizeRound",
    )
    assert ok is True
    assert client.sent_txs[0]["maxFeePerGas"] == 50 * 10**9
    assert client.sent_txs[0]["maxPriorityFeePerGas"] == 10 * 10**9


def test_send_tx_with_retry_eip1559_legacy_fallback():
    client = _StubClient(base_fee=None, priority_fee=0)
    ok = client._send_tx_with_retry(
        _FakeContractFunc([]),
        "test",
        contract_name="Registry",
        function_name="finalizeRound",
    )
    assert ok is True
    assert "maxFeePerGas" not in client.sent_txs[0]


def test_send_tx_with_retry_reorg_reconciles_without_double_send():
    client = _StubClient(base_fee=10 * 10**9, priority_fee=1 * 10**9, reorg_once=True)
    ok = client._send_tx_with_retry(
        _FakeContractFunc([]),
        "test",
        contract_name="Registry",
        function_name="finalizeRound",
    )
    assert ok is True
    assert client.reconciled == 1
    assert len(client.sent_txs) == 1


def test_send_tx_with_retry_reorg_transaction_not_found_resets_nonce():
    from web3.exceptions import TransactionNotFound

    client = _StubClient(base_fee=10 * 10**9, priority_fee=1 * 10**9, reorg_once=True)
    calls = {"receipt": 0}

    def _get_receipt(_tx_hash):
        calls["receipt"] += 1
        if calls["receipt"] == 1:
            raise TransactionNotFound("dropped after reorg")
        return SimpleNamespace(status=1)

    client.w3.eth.get_transaction_receipt = _get_receipt
    ok = client._send_tx_with_retry(
        _FakeContractFunc([]),
        "test",
        contract_name="Registry",
        function_name="finalizeRound",
    )
    assert ok is True
    assert client.reconciled == 1
    assert len(client.sent_txs) == 2
    assert client.sent_txs[0]["nonce"] == client.sent_txs[1]["nonce"]

