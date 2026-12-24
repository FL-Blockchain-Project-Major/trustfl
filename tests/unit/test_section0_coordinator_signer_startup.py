from __future__ import annotations

import pytest

from apps.coordinator.network.server import CoordinatorServer, CoordinatorState
from packages.crypto.trustfl_crypto.merkle import build_round_commitment_bytes


def test_build_round_commitment_normalizes_sha256_prefix():
    root = "a" * 64
    model = "b" * 64
    b1 = build_round_commitment_bytes("fed-1", 1, root, model)
    b2 = build_round_commitment_bytes("fed-1", 1, f"sha256:{root}", f"sha256:{model}")
    assert b1 == b2


def test_coordinator_server_requires_signer_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("TRUSTFL_SIGNER_BACKEND", raising=False)
    monkeypatch.delenv("COORDINATOR_SIGNER_KEY_PATH", raising=False)
    with pytest.raises(RuntimeError, match="Coordinator signer is required in production"):
        CoordinatorServer("127.0.0.1", 0, min_clients=1, num_rounds=1, require_zkp=False)


def test_aggregate_round_without_signer_in_prod_fails_and_advances(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", "true")
    state = CoordinatorState(min_clients=1, num_rounds=2, require_signatures=False)
    state.current_round = 1
    state._round_active = True
    state.registered_clients["c1"] = {"pubkey": "k", "lifecycle": "ACTIVE"}
    state.pending_updates = {
        "c1": {
            "client_id": "c1",
            "update_id": "u1",
            "artifact_hash": "c" * 64,
            "parameters": [[1.0, 2.0]],
            "num_examples": 10,
            "metrics": {"loss": 0.5},
        }
    }
    state._aggregate_round(timed_out=False)
    assert state.current_round == 2
    assert state.round_history[-1]["status"] == "FAILED"
    assert state.round_history[-1]["reason"] == "coordinator_signer_missing"
