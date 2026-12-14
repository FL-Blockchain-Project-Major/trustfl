from unittest.mock import MagicMock

from apps.coordinator.network.server import CoordinatorState, _wire_message
from packages.crypto.trustfl_crypto.keys import ClientIdentity


def test_self_signed_attacker_key_does_not_evict_active_client(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", "true")
    victim = ClientIdentity.generate("client-1")
    attacker = ClientIdentity.generate("client-1")

    state = CoordinatorState(min_clients=1, num_rounds=1, require_signatures=True)
    state.registered_clients["client-1"] = {
        "pubkey": victim.public_key_b64,
        "lifecycle": "ACTIVE",
    }

    auth_record = MagicMock()
    auth_record.active = True
    auth_record.lifecycle = "ACTIVE"
    auth_record.public_key_b64 = victim.public_key_b64
    auth_record.consume_nonce = MagicMock(return_value=True)

    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=auth_record)
    ctx.__exit__ = MagicMock(return_value=False)

    state.persistence = MagicMock()
    state.persistence.authorized_client = MagicMock(return_value=ctx)

    nonce = "nonce-attacker-1"
    msg = _wire_message("trustfl-registration-v1", "client-1", attacker.public_key_b64, nonce)
    sig = attacker.sign(msg)

    ok = state.verify_registration_proof(
        cid="client-1",
        public_key_b64=attacker.public_key_b64,
        nonce=nonce,
        signature=sig,
    )
    assert ok is False
    assert state.registered_clients["client-1"]["lifecycle"] == "ACTIVE"
    assert state.registered_clients["client-1"]["pubkey"] == victim.public_key_b64
