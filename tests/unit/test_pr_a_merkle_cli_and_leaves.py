from __future__ import annotations

import hashlib
import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path

from packages.crypto.trustfl_crypto.merkle import MerkleTree

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "verify_round.py"


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    # Run with system python3 -I (isolated mode) to block third-party venv imports
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_verify_round_cli_stdlib_clean_and_tamper(tmp_path: Path):
    art1 = b"model-weights-1"
    art2 = b"model-weights-2"
    h1 = hashlib.sha256(art1).hexdigest()
    h2 = hashlib.sha256(art2).hexdigest()
    leaves = sorted([h1, h2])
    root = MerkleTree(leaves).root_hex

    f1 = tmp_path / "art1.bin"
    f2 = tmp_path / "art2.bin"
    f1.write_bytes(art1)
    f2.write_bytes(art2)

    state = {
        "leaves": leaves,
        "root": root,
        "chain_root": root,
        "expected_key": "read-key-123",
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.headers.get("Authorization") != f"Bearer {state['expected_key']}":
                self.send_response(401)
                self.end_headers()
                return
            if self.path == "/rounds/fed-default_round1":
                body = {"data": {"merkle_root": state["root"], "merkle_leaves": state["leaves"]}}
            elif self.path == "/rounds/fed-default_round1/artifacts":
                body = {
                    "data": [
                        {"update_id": "u1", "client_id": "c1", "artifact_id": "a1", "artifact_hash": h1, "storage_uri": str(f1)},
                        {"update_id": "u2", "client_id": "c2", "artifact_id": "a2", "artifact_hash": h2, "storage_uri": str(f2)},
                    ]
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            raw = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x" + state["chain_root"]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(raw)

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        # 1. Clean round passes with read key
        res = _run_cli(["--round-id", "1", "--api-url", base, "--api-key", "read-key-123"])
        assert res.returncode == 0, res.stderr
        assert "OK round=fed-default_round1" in res.stdout

        # 2. Wrong key gives clean error
        res_bad_key = _run_cli(["--round-id", "1", "--api-url", base, "--api-key", "wrong"])
        assert res_bad_key.returncode == 1
        assert "HTTP 401" in res_bad_key.stderr

        # 3. On-chain root mismatch fails
        state["chain_root"] = "0" * 64
        res_chain = _run_cli([
            "--round-id", "1", "--api-url", base, "--api-key", "read-key-123",
            "--rpc-url", base, "--round-registry-address", "0x0000000000000000000000000000000000000001",
        ])
        assert res_chain.returncode == 1
        assert "on-chain" in res_chain.stderr
        state["chain_root"] = root

        # 4. Swapped leaf fails
        state["leaves"] = ["f" * 64, h2]
        res_leaf = _run_cli(["--round-id", "1", "--api-url", base, "--api-key", "read-key-123"])
        assert res_leaf.returncode == 1
        assert "merkle_leaves" in res_leaf.stderr
        state["leaves"] = leaves

        # 5. Mutated stored artifact fails naming the update
        f1.write_bytes(b"tampered-weights")
        res_tamper = _run_cli(["--round-id", "1", "--api-url", base, "--api-key", "read-key-123"])
        assert res_tamper.returncode == 1
        assert "u1" in res_tamper.stderr
        assert "tampered" in res_tamper.stderr
    finally:
        srv.shutdown()
        srv.server_close()
