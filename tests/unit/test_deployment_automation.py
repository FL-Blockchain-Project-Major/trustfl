from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from subprocess import CompletedProcess

import pytest

from scripts import deploy


def test_endpoint_validation_requires_tls_outside_loopback():
    with pytest.raises(deploy.DeploymentError, match="HTTPS is required"):
        deploy._validate_endpoint(
            "coordinator",
            "http://coordinator.example.test:8100",
            allow_http_loopback=True,
        )

    with pytest.raises(deploy.DeploymentError, match="user information"):
        deploy._validate_endpoint(
            "api",
            "https://user:secret@api.example.test",
            allow_http_loopback=False,
        )

    with pytest.raises(deploy.DeploymentError, match="malformed"):
        deploy._validate_endpoint(
            "api",
            "http://[invalid",
            allow_http_loopback=True,
        )

    assert deploy._validate_endpoint(
        "coordinator",
        "http://127.0.0.1:8100",
        allow_http_loopback=True,
    ).port == 8100


def test_preflight_checks_api_coordinator_ipfs_and_blockchain_over_loopback(capsys):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            response = (
                {"status": "ready", "checks": {"database": "ready"}}
                if self.path == "/health/ready"
                else {"status": "ok"}
            )
            self._send(response)

        def do_POST(self) -> None:
            response = {"ID": "local-test"} if self.path == "/api/v0/id" else {
                "jsonrpc": "2.0",
                "id": 1,
                "result": "0x1",
            }
            self._send(response)

        def _send(self, payload: dict[str, object]) -> None:
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        result = deploy.main(
            [
                "preflight",
                "--api-url",
                base_url,
                "--coordinator-url",
                base_url,
                "--ipfs-api-url",
                base_url,
                "--blockchain-rpc-url",
                base_url,
                "--allow-http-loopback",
            ]
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert result == 0
    assert capsys.readouterr().out.splitlines() == [
        "api: ready",
        "coordinator: ready",
        "ipfs: ready",
        "blockchain: ready",
    ]


def test_preflight_rejects_non_tls_remote_endpoints_without_printing_url(capsys):
    result = deploy.main(
        [
            "preflight",
            "--api-url",
            "http://api.example.test",
            "--coordinator-url",
            "https://coordinator.example.test",
        ]
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "HTTPS is required" in captured.err
    assert "api.example.test" not in captured.err


def test_preflight_reports_api_components_from_http_503(capsys):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/health/ready":
                self.send_response(503)
                response = {
                    "status": "degraded",
                    "checks": {"database": "unavailable", "redis": "ready"},
                }
            else:
                self.send_response(200)
                response = {"status": "ok"}
            body = json.dumps(response).encode()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        result = deploy.main(
            [
                "preflight",
                "--api-url",
                base_url,
                "--coordinator-url",
                base_url,
                "--allow-http-loopback",
            ]
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    captured = capsys.readouterr()
    assert result == 1
    assert "api: readiness failed (database)" in captured.err
    assert "coordinator: ready" in captured.out
    assert base_url not in captured.err


@pytest.mark.parametrize(
    "output",
    [
        json.dumps(
            [
                {"Service": "api", "State": "running", "Health": "healthy"},
                {"Service": "client-init", "State": "exited", "ExitCode": 0},
            ]
        ),
        "\n".join(
            (
                json.dumps({"Service": "api", "State": "running", "Health": "healthy"}),
                json.dumps({"Service": "client-init", "State": "exited", "ExitCode": 0}),
            )
        ),
    ],
)
def test_compose_health_accepts_healthy_and_successfully_completed_services(
    monkeypatch, capsys, output
):
    monkeypatch.setattr(
        deploy,
        "_run_compose",
        lambda *_args, **_kwargs: CompletedProcess([], 0, output, ""),
    )

    assert deploy._compose_health(["docker", "compose"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "api: ready",
        "client-init: completed",
    ]


def test_compose_health_reports_unhealthy_services_as_not_ready(monkeypatch, capsys):
    output = json.dumps(
        [
            {"Service": "api", "State": "running", "Health": "unhealthy"},
            {"Service": "client-init", "State": "exited", "ExitCode": 0},
        ]
    )
    monkeypatch.setattr(
        deploy,
        "_run_compose",
        lambda *_args, **_kwargs: CompletedProcess([], 0, output, ""),
    )

    assert deploy._compose_health(["docker", "compose"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "api: not-ready",
        "client-init: completed",
    ]


def test_compose_health_does_not_accept_starting_healthcheck(monkeypatch, capsys):
    output = json.dumps({"Service": "api", "State": "running", "Health": "starting"})
    monkeypatch.setattr(
        deploy,
        "_run_compose",
        lambda *_args, **_kwargs: CompletedProcess([], 0, output, ""),
    )

    assert deploy._compose_health(["docker", "compose"]) == 1
    assert capsys.readouterr().out.strip() == "api: not-ready"


def test_compose_health_reports_running_without_a_healthcheck_as_ready(monkeypatch, capsys):
    output = json.dumps({"Service": "api", "State": "running"})
    monkeypatch.setattr(
        deploy,
        "_run_compose",
        lambda *_args, **_kwargs: CompletedProcess([], 0, output, ""),
    )

    assert deploy._compose_health(["docker", "compose"]) == 0
    assert capsys.readouterr().out.strip() == "api: ready"
