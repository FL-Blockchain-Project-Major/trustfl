from __future__ import annotations

import json
import logging
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from apps.client.network.agent import DistributedClientAgent
from packages.crypto.trustfl_crypto.keys import ClientIdentity


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _ReusableServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _make_fake_coordinator(port: int, state: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: ARG002
            pass

        def _send(self, code: int, body: dict):
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/status":
                code = state.get("status_code", 200)
                if code != 200:
                    self._send(code, {"error": "injected"})
                    return
                self._send(200, {"status": state["status"], "current_round": state["round"]})
                return
            if self.path.startswith("/round/instructions/"):
                self._send(
                    200,
                    {
                        "is_active": state["active"],
                        "round_id": state["round"],
                        "global_parameters": [[1.0, 2.0]],
                        "config": {"model_version": "mv-1"},
                    },
                )
                return
            self._send(404, {"error": "not found"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw)
            if self.path == "/register":
                code = state.get("register_code", 200)
                if code != 200:
                    self._send(code, {"error": "forbidden"})
                    return
                caps = data.get("capabilities", {})
                state["registrations"].append(
                    (data.get("client_id"), caps.get("public_key"))
                )
                self._send(200, {"accepted": True})
                return
            if self.path == "/heartbeat":
                self._send(200, {"ok": True, "server_round": state["round"]})
                return
            if self.path == "/submit":
                if state.get("fail_submit_code"):
                    self._send(state["fail_submit_code"], {"error": "temporary"})
                    return
                state["submits"].append(data)
                state["active"] = False
                state["status"] = "DONE"
                self._send(200, {"accepted": True})
                return
            self._send(404, {"error": "not found"})

    server = _ReusableServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stub_zkp(monkeypatch):
    fake_zkp = SimpleNamespace(
        field_from_text=lambda _s: "1",
        generate_groth16_proof=lambda *_a: {
            "publicCommitment": "1",
            "proof": {"pi_a": ["1", "2"]},
            "publicSignals": ["1", "2", "3", "4", "5"],
        },
    )
    import sys

    monkeypatch.setitem(sys.modules, "trustfl_zkp", fake_zkp)


def test_client_survives_20s_outage_reregisters_and_reuses_cache(monkeypatch, tmp_path: Path, caplog):
    monkeypatch.setenv("ENVIRONMENT", "development")
    _stub_zkp(monkeypatch)
    port = _free_port()
    state = {
        "status": "ROUND_ACTIVE",
        "round": 1,
        "active": True,
        "fail_submit_code": 503,
        "registrations": [],
        "submits": [],
    }
    server, _ = _make_fake_coordinator(port, state)
    identity = ClientIdentity.generate("client_001")
    train_calls = {"count": 0}

    def train_fn(_r, _p, _c):
        train_calls["count"] += 1
        return [[1.1, 2.2]], 10, {"loss": 0.5}

    agent = DistributedClientAgent(
        client_id="client_001",
        coordinator_url=f"http://127.0.0.1:{port}",
        train_fn=train_fn,
        identity=identity,
        identity_path=str(tmp_path / "private.pem"),
        poll_interval=0.2,
        max_retries=1,
        retry_delay=0.2,
        outage_tolerance_seconds=60.0,
    )
    try:
        with caplog.at_level(logging.INFO):
            assert agent.register() is True
            # First step trains locally, caches result, and hits 503 on /submit -> enters outage.
            assert agent.step() is False
            assert train_calls["count"] == 1
            assert agent._outage_started_at is not None

            # Shut down fake coordinator for 20 seconds.
            server.shutdown()
            server.server_close()

            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                assert agent.step() is False
                assert not agent.failed
                assert not agent._stop_event.is_set()
                time.sleep(0.1)

            # Bring coordinator back up; clear 503 so submit succeeds.
            state["fail_submit_code"] = None
            server, _ = _make_fake_coordinator(port, state)

            # Client re-registers with exact same ID + public key and reuses cached training result.
            assert agent.step() is True
            assert agent.step() is False  # sees DONE
            assert agent.federation_complete is True
            assert not agent.failed
            assert train_calls["count"] == 1
            assert len(state["registrations"]) == 2
            assert state["registrations"][0] == ("client_001", identity.public_key_b64)
            assert state["registrations"][1] == ("client_001", identity.public_key_b64)
            assert len(state["submits"]) == 1

        start_logs = [r for r in caplog.records if "Coordinator outage detected" in r.message]
        end_logs = [r for r in caplog.records if "Coordinator recovered after" in r.message]
        assert len(start_logs) == 1
        assert len(end_logs) == 1
    finally:
        agent.stop()
        server.shutdown()
        server.server_close()


def test_client_exits_immediately_on_401_and_403(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    for code in (401, 403):
        port = _free_port()
        state = {
            "status": "ROUND_ACTIVE",
            "round": 1,
            "active": True,
            "register_code": code,
            "registrations": [],
            "submits": [],
        }
        server, _ = _make_fake_coordinator(port, state)
        agent = DistributedClientAgent(
            client_id="client_001",
            coordinator_url=f"http://127.0.0.1:{port}",
            train_fn=lambda *_a: ([[1.0]], 1, {}),
            identity_path=str(tmp_path / f"id_{code}.pem"),
            max_retries=3,
            retry_delay=5.0,
            outage_tolerance_seconds=600.0,
        )
        try:
            t0 = time.monotonic()
            agent.start_background_loop(wait_for_registration=True)
            elapsed = time.monotonic() - t0
            assert agent.failed is True
            assert agent.is_registered is False
            assert agent._last_http_status == code
            assert agent._stop_event.is_set()
            assert elapsed < 2.0
        finally:
            agent.stop()
            server.shutdown()
            server.server_close()


def test_client_exits_nonzero_when_outage_tolerance_exceeded(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    port = _free_port()
    agent = DistributedClientAgent(
        client_id="client_001",
        coordinator_url=f"http://127.0.0.1:{port}",
        train_fn=lambda *_a: ([[1.0]], 1, {}),
        identity_path=str(tmp_path / "id.pem"),
        max_retries=1,
        retry_delay=0.1,
        outage_tolerance_seconds=0.4,
    )
    t0 = time.monotonic()
    while not agent._stop_event.is_set() and time.monotonic() - t0 < 5.0:
        agent.step()
    assert agent._stop_event.is_set()
    assert agent.failed is True
    assert agent.coordinator_unreachable is True


def test_outage_tolerance_default_is_600_seconds_when_env_unset(monkeypatch, tmp_path: Path):
    """conftest turns tolerance off for legacy tests; the product default must stay 600 s."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("FL_COORDINATOR_OUTAGE_TOLERANCE_SECONDS", raising=False)
    identity = ClientIdentity.generate("client_default")
    agent = DistributedClientAgent(
        client_id="client_default",
        coordinator_url="http://127.0.0.1:8100",
        train_fn=lambda *_a, **_k: None,
        identity=identity,
        identity_path=str(tmp_path / "private.pem"),
    )
    assert agent.outage_tolerance_seconds == 600.0


def test_outage_tolerance_env_zero_disables_it(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("FL_COORDINATOR_OUTAGE_TOLERANCE_SECONDS", "0")
    identity = ClientIdentity.generate("client_zero")
    agent = DistributedClientAgent(
        client_id="client_zero",
        coordinator_url="http://127.0.0.1:8100",
        train_fn=lambda *_a, **_k: None,
        identity=identity,
        identity_path=str(tmp_path / "private.pem"),
    )
    assert agent.outage_tolerance_seconds == 0.0
