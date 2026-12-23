"""Regression tests for coordinator admission and quorum safety."""

import hashlib
import time

from apps.coordinator.network import server
from apps.coordinator.network.server import CoordinatorState


def _h(tag: str) -> str:
    """A real-format artifact hash ('sha256:<hex>'), as storage writes it."""
    return "sha256:" + hashlib.sha256(tag.encode()).hexdigest()



def _registered_state() -> CoordinatorState:
    state = CoordinatorState(min_clients=1, num_rounds=1, require_signatures=False)
    assert state.register_client("client-1", {})
    return state


def test_rejects_non_finite_or_wrong_shaped_update_before_aggregation():
    state = _registered_state()
    state.global_parameters = [[0.0, 0.0]]

    assert not state.submit_update("client-1", 1, [[float("nan"), 1.0]], 1, {})
    assert not state.submit_update("client-1", 1, [[1.0]], 1, {})
    assert state.pending_updates == {}


def test_duplicate_client_update_is_rejected():
    state = _registered_state()
    assert state.submit_update("client-1", 1, [[1.0]], 1, {})
    assert not state.submit_update("client-1", 1, [[2.0]], 1, {})


def test_timeout_without_quorum_records_failed_not_finalized():
    state = CoordinatorState(min_clients=2, num_rounds=1, require_signatures=False)
    assert state.register_client("client-1", {})
    assert state.register_client("client-2", {})
    assert state.submit_update("client-1", 1, [[1.0]], 1, {})

    state._aggregate_round(timed_out=True)

    assert state.round_history == [
        {
            "round": 1,
            "num_successful_clients": 1,
            "timed_out": True,
            "status": "FAILED",
            "metrics": {},
        }
    ]
    # Round advances even without quorum
    assert state.current_round == 2
    # Round should be done since num_rounds=1
    assert state._status_label() == "DONE"


def test_timeout_defers_aggregation_while_valid_update_is_inflight():
    """A slow durable write must not cause a stale-update quorum failure."""
    state = CoordinatorState(
        min_clients=3,
        num_rounds=1,
        round_timeout_seconds=0.0,
        heartbeat_timeout_seconds=60.0,
        require_signatures=False,
    )
    for client_id in ("client-1", "client-2", "client-3"):
        assert state.register_client(client_id, {})

    # Simulate two committed updates while the third has passed admission and
    # is still completing storage/blockchain persistence.
    with state.lock:
        state.pending_updates = {
            "client-1": {"client_id": "client-1", "artifact_hash": _h("client-1"), "parameters": [[1.0]], "num_examples": 1, "metrics": {}},
            "client-2": {"client_id": "client-2", "artifact_hash": _h("client-2"), "parameters": [[3.0]], "num_examples": 1, "metrics": {}},
        }
        state._inflight_updates.add("client-3")
        state.round_start_time = time.time() - 1.0

    state.monitor_tick()

    assert state.current_round == 1
    assert state.round_history == []
    assert state._round_active is True

    with state.lock:
        state._inflight_updates.remove("client-3")
        state.pending_updates["client-3"] = {
            "client_id": "client-3",
            "artifact_hash": _h("client-3"),
            "parameters": [[5.0]],
            "num_examples": 1,
            "metrics": {},
        }

    state._aggregate_round()

    assert state.wait_until_done(timeout=1.0)
    assert state.round_history[0]["num_successful_clients"] == 3
    assert state.round_history[0].get("status") != "FAILED"


def test_timeout_defers_aggregation_while_client_reports_training():
    """CPU-bound training is healthy work, not a missing-client quorum loss."""
    state = CoordinatorState(
        min_clients=2,
        num_rounds=1,
        round_timeout_seconds=0.0,
        heartbeat_timeout_seconds=60.0,
        require_signatures=False,
    )
    assert state.register_client("client-1", {})
    assert state.register_client("client-2", {})
    with state.lock:
        state.pending_updates["client-1"] = {
            "client_id": "client-1",
            "parameters": [[1.0]],
            "num_examples": 1,
            "metrics": {},
        }
        state.registered_clients["client-2"]["status"] = "TRAINING"
        state.round_start_time = time.time() - 1.0

    state.monitor_tick()

    assert state.current_round == 1
    assert state.round_history == []
    assert state._round_active is True


def test_expired_training_lease_cannot_block_timeout(monkeypatch):
    """A client cannot indefinitely defer a round by claiming TRAINING."""
    monkeypatch.setattr(server, "MAX_TRAINING_LEASE_SECONDS", 0.0)
    state = CoordinatorState(
        min_clients=2,
        num_rounds=1,
        round_timeout_seconds=0.0,
        heartbeat_timeout_seconds=60.0,
        require_signatures=False,
    )
    assert state.register_client("client-1", {})
    assert state.register_client("client-2", {})
    state.heartbeat("client-2", "TRAINING")
    with state.lock:
        state.pending_updates["client-1"] = {
            "client_id": "client-1",
            "parameters": [[1.0]],
            "num_examples": 1,
            "metrics": {},
        }
        state.round_start_time = time.time() - 1.0

    state.monitor_tick()

    assert state.round_history[0]["status"] == "FAILED"
