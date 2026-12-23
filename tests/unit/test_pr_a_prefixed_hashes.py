"""Real artifact hashes are 'sha256:<hex>'. Leaf checks and verification must accept that form."""

from __future__ import annotations

import hashlib
import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from packages.crypto.trustfl_crypto.merkle import MerkleTree, normalize_artifact_hash
from packages.storage.trustfl_storage.client import compute_sha256

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_round.py"
HEX = "ab" * 32


def test_normalizer_accepts_real_storage_format_and_bare_hex():
    assert normalize_artifact_hash(compute_sha256(b"weights")) == hashlib.sha256(b"weights").hexdigest()
    assert normalize_artifact_hash(HEX.upper()) == HEX
    assert normalize_artifact_hash(f"sha256:{HEX}") == HEX


@pytest.mark.parametrize("bad", ["", None, "u1", "client_a", "sha256:rejected", "sha256:" + "z" * 64, "ab" * 31])
def test_normalizer_rejects_non_digests(bad):
    with pytest.raises(ValueError):
        normalize_artifact_hash(bad)


def _serve(routes: dict[str, dict]):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_GET(self):
            if self.path in routes:
                raw = json.dumps(routes[self.path]).encode()
                self.send_response(200)
            else:
                raw = b"{}"
                self.send_response(404)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _verify(tmp_path: Path, *, api_hash_prefix: str, leaf_prefix: str, tamper: bool = False):
    blobs = [b"model-weights-1", b"model-weights-2", b"model-weights-3"]
    digests = [hashlib.sha256(b).hexdigest() for b in blobs]
    paths = []
    for i, blob in enumerate(blobs):
        f = tmp_path / f"a{i}.bin"
        f.write_bytes(b"tampered" if tamper and i == 1 else blob)
        paths.append(f)
    leaves = sorted(f"{leaf_prefix}{d}" for d in digests)
    root = MerkleTree(leaves).root_hex
    rnd = "/rounds/fed-default_round1"
    server = _serve(
        {
            rnd: {"data": {"merkle_root": root, "merkle_leaves": leaves}},
            f"{rnd}/artifacts": {
                "data": [
                    {"update_id": f"u{i}", "client_id": f"c{i}", "artifact_hash": f"{api_hash_prefix}{d}", "storage_uri": str(p)}
                    for i, (d, p) in enumerate(zip(digests, paths, strict=True))
                ]
            },
        }
    )
    try:
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--round-id", "1", "--federation-id", "fed-default",
             "--api-url", f"http://127.0.0.1:{server.server_port}", "--api-key", "k"],
            capture_output=True, text=True, timeout=20,
        )
    finally:
        server.shutdown()


def test_cli_verifies_round_with_prefixed_api_hashes_and_bare_leaves(tmp_path):
    r = _verify(tmp_path, api_hash_prefix="sha256:", leaf_prefix="")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("OK round=")


def test_cli_verifies_legacy_round_whose_leaves_were_stored_prefixed(tmp_path):
    r = _verify(tmp_path, api_hash_prefix="sha256:", leaf_prefix="sha256:")
    assert r.returncode == 0, r.stderr


def test_cli_still_detects_a_mutated_artifact_with_prefixed_hashes(tmp_path):
    r = _verify(tmp_path, api_hash_prefix="sha256:", leaf_prefix="", tamper=True)
    assert r.returncode == 1
    assert "tampered" in r.stderr and "u1" in r.stderr
