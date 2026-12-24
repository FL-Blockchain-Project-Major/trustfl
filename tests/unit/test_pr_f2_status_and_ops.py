from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from apps.coordinator.network.server import CoordinatorServer
from packages.crypto.trustfl_crypto.keys import ClientIdentity
from tests.request_auth_helpers import signed_headers


def _get(url: str, headers: dict[str, str] | None = None) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_coordinator_status_scoping_and_metrics(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("API_ADMIN_KEY", "test-admin-key-f2")
    monkeypatch.setenv("COORDINATOR_REQUIRE_SIGNATURES", "true")
    monkeypatch.setenv("COORDINATOR_ENROLLMENT_TOKEN", "enroll-tok-f2")
    monkeypatch.delenv("COORDINATOR_AUTH_TOKEN", raising=False)

    ident = ClientIdentity.generate("client-f2")
    server = CoordinatorServer("127.0.0.1", 0, min_clients=1, num_rounds=1, require_signatures=True)
    server.state.registered_clients[ident.client_id] = {
        "pubkey": ident.public_key_b64,
        "lifecycle": "ACTIVE",
        "status": "ONLINE",
        "last_heartbeat": time.time(),
    }
    server.start()
    try:
        port = server._httpd.server_address[1]
        base = f"http://127.0.0.1:{port}"

        # /health unauthenticated -> 200
        code, body = _get(f"{base}/health")
        assert code == 200
        assert json.loads(body)["status"] == "ok"

        # /metrics unauthenticated -> includes S9 counters
        code, metrics_text = _get(f"{base}/metrics")
        assert code == 200
        assert "trustfl_coordinator_round_number" in metrics_text
        assert "trustfl_coordinator_lease_held" in metrics_text
        assert "trustfl_coordinator_accepted_updates" in metrics_text
        assert "trustfl_coordinator_rate_limited_total" in metrics_text
        assert "trustfl_coordinator_audit_events_total" in metrics_text

        # /status unauthenticated -> 401/426 (no protocol header)
        code, _ = _get(f"{base}/status")
        assert code in {401, 426}

        # /status with admin bearer key -> full body
        code, body = _get(f"{base}/status", headers={"Authorization": "Bearer test-admin-key-f2"})
        assert code == 200
        full = json.loads(body)
        assert "current_round" in full
        assert "active_clients" in full

        # /status with signed v2 client -> minimal body
        headers = signed_headers(ident, "GET", "/status", b"")
        headers["Authorization"] = "Bearer enroll-tok-f2"
        code, body = _get(f"{base}/status", headers=headers)
        assert code == 200
        minimal = json.loads(body)
        assert set(minimal.keys()) == {"current_round", "status"}
    finally:
        server.stop()
