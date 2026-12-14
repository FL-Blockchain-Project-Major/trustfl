from unittest.mock import MagicMock

from apps.coordinator.network.server import CoordinatorState


def test_bad_signature_register_does_not_evict_active_client(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", "true")
    state = CoordinatorState(min_clients=1, num_rounds=1, require_signatures=True)
    state.registered_clients["client-1"] = {
        "pubkey": "valid-pubkey-b64",
        "lifecycle": "ACTIVE",
    }

    auth_record = MagicMock()
    auth_record.active = True
    auth_record.lifecycle = "ACTIVE"
    auth_record.public_key_b64 = "valid-pubkey-b64"
    auth_record.consume_nonce = MagicMock(return_value=True)

    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=auth_record)
    ctx.__exit__ = MagicMock(return_value=False)

    state.persistence = MagicMock()
    state.persistence.authorized_client = MagicMock(return_value=ctx)

    # Attacker sends mismatched pubkey and invalid signature
    ok = state.verify_registration_proof(
        cid="client-1",
        public_key_b64="attacker-pubkey-b64",
        nonce="nonce-123",
        signature="invalid-sig",
    )
    assert ok is False
    assert state.registered_clients["client-1"]["lifecycle"] == "ACTIVE"
    assert state.registered_clients["client-1"]["pubkey"] == "valid-pubkey-b64"
