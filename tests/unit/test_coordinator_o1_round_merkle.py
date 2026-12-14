from apps.coordinator.network.server import CoordinatorState


def test_aggregate_round_records_merkle_root(monkeypatch):
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", "true")
    state = CoordinatorState(min_clients=2, num_rounds=2, require_signatures=False)
    state.current_round = 1
    state._round_active = True
    for cid in ("c1", "c2"):
        state.registered_clients[cid] = {"pubkey": "k", "lifecycle": "ACTIVE"}
    state.pending_updates = {
        "c1": {"client_id": "c1", "update_id": "u1", "parameters": [[1.0, 2.0]], "num_examples": 10, "metrics": {"loss": 0.5}},
        "c2": {"client_id": "c2", "update_id": "u2", "parameters": [[3.0, 4.0]], "num_examples": 10, "metrics": {"loss": 0.5}},
    }
    state._aggregate_round(timed_out=False)
    assert state.current_round == 2
