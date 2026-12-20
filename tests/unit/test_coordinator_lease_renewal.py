from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from apps.coordinator.network.server import CoordinatorServer, CoordinatorState


class _LeasePersistence:
    def __init__(self, results: list[bool] | None = None) -> None:
        self.results = iter(results or [])
        self.calls = 0
        self.renewed = threading.Event()

    def acquire_lease(self, ttl_seconds: int = 30) -> bool:
        del ttl_seconds
        self.calls += 1
        self.renewed.set()
        return next(self.results, True)

    def release_lease(self) -> None:
        pass

    def restore_state(self) -> dict:
        return {}


def test_lease_renewal_is_independent_of_monitor_interval(monkeypatch):
    monkeypatch.setenv("COORDINATOR_LEASE_TTL_SECONDS", "1")
    persistence = _LeasePersistence()
    server = CoordinatorServer.__new__(CoordinatorServer)
    server.persistence = persistence
    server.state = SimpleNamespace(fence_lease_loss=lambda: None)
    server._stop_event = threading.Event()
    thread = threading.Thread(target=server._lease_renewal_loop, daemon=True)
    thread.start()
    assert persistence.renewed.wait(timeout=1)
    time.sleep(0.6)
    server._stop_event.set()
    thread.join(timeout=1)
    assert persistence.calls >= 2, "lease must renew without waiting for monitor_tick"


def test_renewal_failure_immediately_fences_state_changes(monkeypatch):
    monkeypatch.setenv("COORDINATOR_LEASE_TTL_SECONDS", "1")
    persistence = _LeasePersistence([True, False])
    state = CoordinatorState(require_zkp=False)
    state.registered_clients["client"] = {"status": "ONLINE", "lifecycle": "ACTIVE"}
    server = CoordinatorServer.__new__(CoordinatorServer)
    server.persistence = persistence
    server.state = state
    server._stop_event = threading.Event()
    thread = threading.Thread(target=server._lease_renewal_loop, daemon=True)
    thread.start()
    deadline = time.monotonic() + 1
    while state.abort_reason != "COORDINATOR_LEASE_LOST" and time.monotonic() < deadline:
        time.sleep(0.01)
    server._stop_event.set()
    thread.join(timeout=1)
    assert persistence.calls >= 2
    assert state.abort_reason == "COORDINATOR_LEASE_LOST"
    assert state.heartbeat("client", "ONLINE") is None
