"""scripts/verify_round.py, run exactly as CI runs it: a plain script, cwd-independent.

Regression: the script imported ``packages...`` without the repo root on sys.path (crashing with
ModuleNotFoundError in compose-e2e) and authenticated with ``X-API-Key``, which the API ignores
(it only reads ``Authorization: Bearer``).
"""

from __future__ import annotations

import hashlib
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
BLOBS = [b"model-weights-1", b"model-weights-2", b"model-weights-3"]  # odd leaf count on purpose
HASHES = [hashlib.sha256(b).hexdigest() for b in BLOBS]
ROOT = MerkleTree(sorted(HASHES)).root_hex


def _make_server(stored_root: str, updates: list[dict], leaves: list[str] | None = None) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence
            pass

        def do_GET(self):  # noqa: N802
            if self.headers.get("Authorization") != f"Bearer {API_KEY}":
                self.send_response(401)
                self.end_headers()
                return
            if self.path == "/rounds/fed-default_round1":
                body = {"data": {"merkle_root": stored_root, "merkle_leaves": leaves}}
            elif self.path == "/rounds/fed-default_round1/artifacts":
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


def _updates(tmp_path: Path, blobs: list[bytes], advertised: list[str] | None = None) -> list[dict]:
    """Accepted updates as the API returns them: real 'sha256:<hex>' hashes and a fetchable artifact."""
    rows = []
    for i, blob in enumerate(blobs):
        f = tmp_path / f"artifact_{i}.bin"
        f.write_bytes(blob)
        digest = advertised[i] if advertised else hashlib.sha256(blob).hexdigest()
        rows.append(
            {"update_id": f"u{i}", "client_id": f"client_{i}", "artifact_hash": f"sha256:{digest}", "storage_uri": str(f)}
        )
    return rows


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

    def start(stored_root: str, updates: list[dict], leaves: list[str] | None = None) -> int:
        server = _make_server(stored_root, updates, leaves)
        servers.append(server)
        return server.server_address[1]

    yield start
    for server in servers:
        server.shutdown()


def test_matching_root_passes(serve, tmp_path):
    result = _run(serve(ROOT, _updates(tmp_path, BLOBS), sorted(HASHES)), tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"OK round=fed-default_round1: root={ROOT}" in result.stdout


def test_stored_artifact_that_no_longer_matches_its_hash_fails(serve, tmp_path):
    mutated = [BLOBS[0], b"mutated-on-disk", BLOBS[2]]
    # The API still advertises the original hashes; the stored bytes were changed afterwards.
    result = _run(serve(ROOT, _updates(tmp_path, mutated, HASHES), sorted(HASHES)), tmp_path)
    assert result.returncode == 1
    assert "FAIL" in result.stderr and "tampered" in result.stderr and "u1" in result.stderr


def test_missing_update_fails(serve, tmp_path):
    result = _run(serve(ROOT, _updates(tmp_path, BLOBS[:2], HASHES[:2]), sorted(HASHES[:2])), tmp_path)
    assert result.returncode == 1
    assert "FAIL" in result.stderr


def test_wrong_api_key_is_a_clear_failure_not_a_traceback(serve, tmp_path):
    result = _run(serve(ROOT, _updates(tmp_path, BLOBS), sorted(HASHES)), tmp_path, key="wrong-key")
    assert result.returncode == 1
    assert "FAIL" in result.stderr and "401" in result.stderr
    assert "Traceback" not in result.stderr
