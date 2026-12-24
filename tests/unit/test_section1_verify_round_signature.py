from __future__ import annotations

import base64
import hashlib
import http.server
import json
import threading
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from packages.crypto.trustfl_crypto.merkle import MerkleTree, build_round_commitment_bytes
from scripts import verify_round


def test_verify_round_coordinator_signature_valid_and_tampered(tmp_path: Path, capsys):
    art = b"weights-v1"
    h = hashlib.sha256(art).hexdigest()
    art_file = tmp_path / "u1.bin"
    art_file.write_bytes(art)
    root = MerkleTree([h]).root_hex
    model_hash = "b" * 64

    priv = Ed25519PrivateKey.generate()
    pub_b64 = base64.b64encode(
        priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode("ascii")
    commitment = build_round_commitment_bytes("fed-default", 1, root, model_hash)
    sig_b64 = base64.b64encode(priv.sign(commitment)).decode("ascii")

    state = {
        "sig": sig_b64,
        "pub": pub_b64,
        "root": root,
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.path == "/rounds/fed-default_round1":
                body = {
                    "data": {
                        "merkle_root": state["root"],
                        "merkle_leaves": [h],
                        "model_version": model_hash,
                        "coordinator_signature": state["sig"],
                        "coordinator_public_key": state["pub"],
                    }
                }
            elif self.path == "/rounds/fed-default_round1/artifacts":
                body = {
                    "data": [
                        {
                            "update_id": "u1",
                            "client_id": "c1",
                            "artifact_id": "a1",
                            "artifact_hash": f"sha256:{h}",
                            "storage_uri": f"file://{art_file}",
                        }
                    ]
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(body).encode("utf-8")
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
        rc = verify_round.main(
            ["--round-id", "1", "--api-url", base, "--api-key", "k", "--require-coordinator-signature"]
        )
        assert rc == 0, capsys.readouterr().err

        # Tamper signature -> must fail
        state["sig"] = base64.b64encode(b"\x00" * 64).decode("ascii")
        rc_bad = verify_round.main(
            ["--round-id", "1", "--api-url", base, "--api-key", "k", "--require-coordinator-signature"]
        )
        assert rc_bad == 1
        assert "invalid coordinator signature" in capsys.readouterr().err
    finally:
        srv.shutdown()
        srv.server_close()
