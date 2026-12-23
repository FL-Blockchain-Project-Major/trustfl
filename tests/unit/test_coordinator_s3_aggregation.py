import hashlib

from apps.coordinator.network.server import CoordinatorState


def _h(tag: str) -> str:
    """A real-format artifact hash ('sha256:<hex>'), as storage writes it."""
    return "sha256:" + hashlib.sha256(tag.encode()).hexdigest()


def test_round1_malformed_shape_quarantined_and_round_completes(monkeypatch):
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", "true")
    state = CoordinatorState(min_clients=2, num_rounds=2, require_signatures=False)
    state.current_round = 1
    state._round_active = True
    state.global_parameters = []
    for cid in ("c1", "c2", "c3"):
        state.registered_clients[cid] = {"pubkey": "k", "lifecycle": "ACTIVE"}
    state.pending_updates = {
        "c1": {
            "client_id": "c1",
            "update_id": "u1",
            "artifact_hash": _h("u1"),
            "parameters": [[1.0, 2.0]],
            "num_examples": 10,
            "metrics": {"loss": 0.5},
        },
        "c2": {
            "client_id": "c2",
            "update_id": "u2",
            "artifact_hash": _h("u2"),
            "parameters": [[3.0, 4.0]],
            "num_examples": 10,
            "metrics": {"loss": 0.5},
        },
        "c3": {
            "client_id": "c3",
            "update_id": "u3",
            "artifact_hash": _h("u3"),
            "parameters": [[9.0, 9.0, 9.0]],
            "num_examples": 10,
            "metrics": {"loss": 0.5},
        },
    }

    state._aggregate_round(timed_out=False)

    assert state.current_round == 2
    assert state.global_parameters is not None
    assert state._aggregation_in_progress is False
    assert "c3" in state.quarantined_updates
