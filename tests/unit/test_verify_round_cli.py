"""scripts/verify_round.py, run exactly as CI runs it: a plain script, cwd-independent.

Regression: the script imported ``packages...`` without the repo root on sys.path (crashing with
ModuleNotFoundError in compose-e2e) and authenticated with ``X-API-Key``, which the API ignores
(it only reads ``Authorization: Bearer``).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from packages.crypto.trustfl_crypto.merkle import MerkleTree

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "verify_round.py"
API_KEY = "test-admin-key"
HASHES = ["a" * 64, "b" * 64, "c" * 64]  # odd leaf count on purpose
ROOT = MerkleTree(HASHES).root_hex


def _make_server(stored_root: str, updates: list[dict]) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence
            pass

        def do_GET(self):  # noqa: N802
            if self.headers.get("Authorization") != f"Bearer {API_KEY}":
                self.send_response(401)
                self.end_headers()
                return
            if self.path == "/rounds/fed-default_round1":
                body = {"data": {"merkle_root": stored_root}}
            elif self.path == "/updates/round/fed-default_round1":
                body = {"data": updates}
            else:
                self.send_response(404)
                self.end_headers()
                return
            payload = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _updates(hashes: list[str]) -> list[dict]:
    return [
        {"client_id": f"client_{i}", "status": "AGGREGATED", "artifact_hash": h}
        for i, h in enumerate(hashes)
    ]


# CI runs the script on the bare runner (standard library only). Simulate that by making every
# third-party import fail, so the script cannot quietly depend on the project's dependencies
# (an earlier version imported the trustfl_crypto package, which needs `cryptography`).
_BARE_RUNNER = """
import runpy, sys
for name in ("cryptography", "numpy", "pydantic", "sqlalchemy", "requests", "fastapi", "torch"):
    sys.modules[name] = None
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def _run(port: int, tmp_path: Path, key: str | None = API_KEY) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "API_ADMIN_KEY"}}
    if key:
        env["API_ADMIN_KEY"] = key
    return subprocess.run(
        [
            sys.executable,
            "-c",
            _BARE_RUNNER,
            str(SCRIPT),
            "--round-id",
            "1",
            "--api-url",
            f"http://127.0.0.1:{port}",
        ],
        cwd=tmp_path,  # not the repo root, like an arbitrary CI working directory
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.fixture()
def serve():
    servers: list[HTTPServer] = []

    def start(stored_root: str, updates: list[dict]) -> int:
        server = _make_server(stored_root, updates)
        servers.append(server)
        return server.server_address[1]

    yield start
    for server in servers:
        server.shutdown()


def test_matching_root_passes(serve, tmp_path):
    result = _run(serve(ROOT, _updates(HASHES)), tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"OK round=fed-default_round1: root={ROOT}" in result.stdout


def test_tampered_update_hash_fails(serve, tmp_path):
    tampered = [HASHES[0], "d" * 64, HASHES[2]]
    result = _run(serve(ROOT, _updates(tampered)), tmp_path)
    assert result.returncode == 1
    assert "FAIL" in result.stderr and "!= stored" in result.stderr


def test_missing_update_fails(serve, tmp_path):
    result = _run(serve(ROOT, _updates(HASHES[:2])), tmp_path)
    assert result.returncode == 1
    assert "FAIL" in result.stderr


def test_wrong_api_key_is_a_clear_failure_not_a_traceback(serve, tmp_path):
    result = _run(serve(ROOT, _updates(HASHES)), tmp_path, key="wrong-key")
    assert result.returncode == 1
    assert "FAIL" in result.stderr and "401" in result.stderr
    assert "Traceback" not in result.stderr
