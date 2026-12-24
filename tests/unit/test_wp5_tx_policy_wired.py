"""tx_policy must be a real, importable, *used* part of BlockchainClient."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from packages.blockchain.trustfl_blockchain.client import BlockchainClient
from packages.blockchain.trustfl_blockchain.tx_policy import TxPolicy


def _client(build_gas=100_000, send_error=None):
    c = BlockchainClient.__new__(BlockchainClient)
    c._tx_lock = threading.RLock()
    c._nonce_lock = threading.Lock()
    c._next_nonce = 7
    c._pending_transactions = {}
    c._rpc_urls = ["http://x"]
    c.max_retries = 3
    c.tx_policy = TxPolicy(gas_buffer_pct=20)
    c.records, c.signed, c.sends = [], [], []
    c.account = SimpleNamespace(
        address="0xabc",
        sign_transaction=lambda tx: (c.signed.append(tx), SimpleNamespace(raw_transaction=b"raw"))[1],
    )

    def send_raw(_raw):
        c.sends.append(1)
        if send_error:
            raise RuntimeError(send_error)
        return SimpleNamespace(hex=lambda: "0xhash")

    c.w3 = SimpleNamespace(
        eth=SimpleNamespace(
            get_transaction_count=lambda *_a, **_k: 7,
            get_block=lambda *_a, **_k: {"baseFeePerGas": None, "hash": "0xblock"},
            send_raw_transaction=send_raw,
            wait_for_transaction_receipt=lambda *_a, **_k: SimpleNamespace(
                status=1, blockHash="0xblock", blockNumber=1
            ),
        )
    )
    c._wait_for_finality = lambda _r: None
    c._record_transaction = lambda *a: c.records.append(a)
    c._failover_rpc = lambda: False
    fn = SimpleNamespace(build_transaction=lambda p: {**p, "gas": build_gas})
    return c, fn


def _send(c, fn):
    return c._send_tx_with_retry(
        fn, "ctx", contract_name="C", function_name="f", entity_id="1", entity_type="round"
    )


def test_gas_estimate_gets_the_policy_buffer_before_signing():
    c, fn = _client(build_gas=100_000)
    assert _send(c, fn) is True
    assert c.signed[0]["gas"] == 120_000


def test_deterministic_revert_is_not_retried():
    c, fn = _client(send_error="execution reverted: RoundRegistry: round already exists")
    assert _send(c, fn) is False
    assert len(c.sends) == 1
    assert c.records[-1][5] == "FAILED"


def test_transient_error_is_still_retried(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_a: None)
    c, fn = _client(send_error="connection timed out")
    assert _send(c, fn) is False
    assert len(c.sends) == 3
