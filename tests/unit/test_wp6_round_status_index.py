"""create_round/activate_round must read `status` from the new 4-field TrainingRound.

TrainingRound is now (inputModelHash, outputModelHash, merkleRoot, status); the old
3-field layout put status at index 2, where a bytes32 merkleRoot now lives.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

from packages.blockchain.trustfl_blockchain.client import BlockchainClient

ZERO = b"\x00" * 32


def _client(round_tuple):
    client = BlockchainClient.__new__(BlockchainClient)
    client._tx_lock = threading.RLock()
    client._pending_transactions = {}
    sent = []

    class _Call:
        def __init__(self, value=None):
            self._value = value

        def call(self):
            return self._value

    class _Fns:
        def getRound(self, _round_id):
            return _Call(round_tuple)

        def createRound(self, *args):
            sent.append(("createRound", args))
            return _Call()

        def activateRound(self, *args):
            sent.append(("activateRound", args))
            return _Call()

    client.round_registry = SimpleNamespace(functions=_Fns())
    client._send_tx_with_retry = lambda *_a, **_kw: True
    return client, sent


def test_create_round_on_new_round_sends_tx_instead_of_crashing():
    client, sent = _client((ZERO, ZERO, ZERO, 0))  # status None
    assert client.create_round(1, "v1") is True
    assert [name for name, _ in sent] == ["createRound"]


def test_create_round_is_idempotent_when_round_exists():
    client, sent = _client((b"\x01" * 32, ZERO, ZERO, 1))  # status Created
    assert client.create_round(1, "v1") is True
    assert sent == []


def test_activate_round_reads_status_from_last_field():
    client, sent = _client((b"\x01" * 32, ZERO, ZERO, 1))  # Created
    assert client.activate_round(1) is True
    assert [name for name, _ in sent] == ["activateRound"]


def test_activate_round_already_active_is_a_no_op():
    client, sent = _client((b"\x01" * 32, ZERO, ZERO, 2))  # Active
    assert client.activate_round(1) is True
    assert sent == []
