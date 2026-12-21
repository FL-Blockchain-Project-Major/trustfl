"""Protocol-v2 request authentication acceptance through real HTTP components."""

from __future__ import annotations

import base64
import http.client
import json
import socket
import time
import uuid

import pytest

from apps.client.network.agent import DistributedClientAgent
from apps.coordinator.network.request_auth import body_sha256_hex, build_request_signature_payload
from apps.coordinator.network.server import CoordinatorServer
from packages.crypto.trustfl_crypto.keys import ClientIdentity

pytestmark = pytest.mark.integration


@pytest.fixture
def signed_server(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("COORDINATOR_INSECURE_DEV_AUTH", "false")
    monkeypatch.setenv("COORDINATOR_MAX_CONCURRENT_REQUESTS_PER_CLIENT", "1")
    monkeypatch.setenv("COORDINATOR_READ_DEADLINE_SECONDS", "0.1")
    identity = ClientIdentity.generate("request-auth-client")
    monkeypatch.setenv(
        "COORDINATOR_ENROLLMENT_ALLOWLIST", json.dumps({identity.client_id: identity.public_key_b64})
    )
    try:
        server = CoordinatorServer(
            host="127.0.0.1", port=0, min_clients=1, require_signatures=True, require_zkp=False
        )
    except PermissionError:
        pytest.skip("Sandbox disallows loopback sockets; CI executes real HTTP acceptance")
    server.start()
    try:
        yield server, identity
    finally:
        server.stop()


def _headers(identity: ClientIdentity, method: str, path: str, body: bytes) -> dict[str, str]:
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    payload = build_request_signature_payload(
        method, path, timestamp, nonce, body_sha256_hex(body)
    )
    return {
        "Content-Type": "application/json",
        "X-TrustFL-Protocol-Version": "2",
        "X-TrustFL-Client-ID": identity.client_id,
        "X-TrustFL-Timestamp": timestamp,
        "X-TrustFL-Nonce": nonce,
        "X-TrustFL-Signature": base64.b64encode(identity.sign(payload)).decode("ascii"),
    }


def _post(server, path: str, body: bytes, headers: dict[str, str]) -> tuple[int, dict]:
    port = server._httpd.server_address[1]
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    connection.request("POST", path, body=body, headers=headers)
    response = connection.getresponse()
    payload = json.loads(response.read())
    connection.close()
    return response.status, payload


def test_client_registers_and_body_tampering_is_rejected(signed_server):
    server, identity = signed_server
    port = server._httpd.server_address[1]
    agent = DistributedClientAgent(
        client_id=identity.client_id,
        coordinator_url=f"http://127.0.0.1:{port}",
        train_fn=lambda *_args: ([[1.0]], 1, {"loss": 0.1}),
        identity=identity,
    )
    assert agent.register() is True

    body = json.dumps({"client_id": identity.client_id, "status": "ONLINE"}).encode()
    tampered = json.dumps({"client_id": identity.client_id, "status": "TRAINING"}).encode()
    status, _ = _post(server, "/heartbeat", tampered, _headers(identity, "POST", "/heartbeat", body))
    assert status == 401


def test_old_protocol_and_mismatched_claimed_client_are_clear_rejections(signed_server):
    server, identity = signed_server
    body = json.dumps({"client_id": "other-client", "status": "ONLINE"}).encode()
    headers = _headers(identity, "POST", "/heartbeat", body)
    status, payload = _post(server, "/heartbeat", body, headers)
    assert status == 403
    assert "claimed client id" in payload["error"]

    headers.pop("X-TrustFL-Protocol-Version")
    status, payload = _post(server, "/heartbeat", body, headers)
    assert status == 426
    assert "protocol version 2" in payload["error"]


def test_per_client_submit_limit_rejects_excess_requests(signed_server, monkeypatch):
    server, identity = signed_server
    del monkeypatch
    port = server._httpd.server_address[1]
    agent = DistributedClientAgent(
        client_id=identity.client_id,
        coordinator_url=f"http://127.0.0.1:{port}",
        train_fn=lambda *_args: ([[1.0]], 1, {"loss": 0.1}),
        identity=identity,
    )
    assert agent.register() is True
    assert server._httpd.RequestHandlerClass._client_limiter.acquire(identity.client_id)
    try:
        body = json.dumps({"client_id": identity.client_id}).encode()
        status, payload = _post(server, "/submit", body, _headers(identity, "POST", "/submit", body))
        assert status == 429
        assert payload["error"] == "too many concurrent requests for client"
    finally:
        server._httpd.RequestHandlerClass._client_limiter.release(identity.client_id)


def test_real_server_cuts_off_slow_loris_and_rejects_oversized_body(signed_server):
    server, _identity = signed_server
    port = server._httpd.server_address[1]
    with socket.create_connection(("127.0.0.1", port), timeout=2) as conn:
        conn.sendall(b"POST /heartbeat HTTP/1.1\r\nHost: localhost\r\nContent-Length: 10\r\n\r\n{")
        time.sleep(0.2)
        response = conn.recv(4096)
    assert b"408" in response

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    connection.request("POST", "/heartbeat", headers={"Content-Length": str(128 * 1024 * 1024 + 1)})
    response = connection.getresponse()
    assert response.status == 413
    connection.close()
