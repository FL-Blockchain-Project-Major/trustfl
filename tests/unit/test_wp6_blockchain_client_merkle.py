from __future__ import annotations

import hashlib
from types import SimpleNamespace

from packages.blockchain.trustfl_blockchain.client import BlockchainClient, _to_bytes32


def test_to_bytes32_handles_hex_and_strings():
    h = hashlib.sha256(b"abc").hexdigest()
    assert _to_bytes32(h) == bytes.fromhex(h)
    assert _to_bytes32("0x" + h) == bytes.fromhex(h)
    assert len(_to_bytes32("model_v1")) == 32


def test_blockchain_client_finalize_and_get_merkle_root():
    client = BlockchainClient.__new__(BlockchainClient)
    import threading

    client._tx_lock = threading.RLock()
    captured = {}

    class _MockFn:
        def __init__(self, ret=None):
            self._ret = ret

        def call(self):
            return self._ret

    class _MockFunctions:
        def getRound(self, _round_id):
            return _MockFn((b"\x01" * 32, b"\x00" * 32, b"\x00" * 32, 2))

        def finalizeRound(self, round_id, model_b32, root_b32):
            captured["args"] = (round_id, model_b32, root_b32)
            return _MockFn()

        def getRoundMerkleRoot(self, _round_id):
            return _MockFn(bytes.fromhex("ab" * 32))

    client.round_registry = SimpleNamespace(functions=_MockFunctions())
    client._send_tx_with_retry = lambda *_a, **_kw: True

    root_hex = "ab" * 32
    assert client.finalize_round(1, "model_v2", merkle_root=root_hex) is True
    assert captured["args"][0] == 1
    assert captured["args"][2] == bytes.fromhex(root_hex)
    assert client.get_round_merkle_root(1) == root_hex
