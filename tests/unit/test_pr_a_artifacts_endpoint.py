"""GET /rounds/{id}/artifacts against the REAL ORM models, and verify_round over ipfs:// URIs.

compose-e2e hit HTTP 500 here: the service read ModelArtifact.storage_uri / .ipfs_cid, which do not
exist (the column is ``uri``). The earlier tests mocked the API, so nothing exercised the real rows.
"""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

os.environ.setdefault("ENVIRONMENT", "development")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from apps.api.api.db.models import (
    Base,
    Client,
    Federation,
    ModelArtifact,
    Round,
    RoundStatus,
    Update,
    UpdateStatus,
)
from apps.api.api.db.session import get_db
from apps.api.api.security.auth import AuthContext
from apps.api.main import app
from packages.crypto.trustfl_crypto.merkle import MerkleTree

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_round.py"


def _seed(Session, blobs: list[bytes], uris: list[str]):
    digests = [hashlib.sha256(b).hexdigest() for b in blobs]
    with Session() as db:
        db.add(Federation(id="fed1", name="Fed 1"))
        for i in range(len(blobs) + 2):
            db.add(Client(id=f"c{i}", federation_id="fed1", public_key_b64=f"pk{i}"))
        db.add(Round(id="fed1_round1", federation_id="fed1", round_number=1, status=RoundStatus.FINALIZED,
                     merkle_root=MerkleTree(sorted(digests)).root_hex, merkle_leaves=json.dumps(sorted(digests))))
        for i, (d, uri) in enumerate(zip(digests, uris, strict=True)):
            # Shaped exactly like CoordinatorPersistence.record_update: artifact id == update id.
            db.add(ModelArtifact(id=f"u{i}", federation_id="fed1", round_number=1, client_id=f"c{i}",
                                 uri=uri, sha256_hash=f"sha256:{d}"))
            db.add(Update(id=f"u{i}", round_id="fed1_round1", client_id=f"c{i}", status=UpdateStatus.AGGREGATED,
                          artifact_id=f"u{i}", artifact_hash=f"sha256:{d}"))
        n = len(blobs)
        for j, st in enumerate((UpdateStatus.REJECTED, UpdateStatus.SUBMITTED)):  # must NOT be returned
            db.add(ModelArtifact(id=f"x{j}", federation_id="fed1", round_number=1, client_id=f"c{n + j}",
                                 uri="ipfs://QmNotALeaf", sha256_hash="sha256:" + "0" * 64))
            db.add(Update(id=f"x{j}", round_id="fed1_round1", client_id=f"c{n + j}", status=st,
                          artifact_id=f"x{j}", artifact_hash="sha256:" + "0" * 64))
        db.commit()
    return digests


def test_round_artifacts_endpoint_works_on_real_rows_and_only_lists_aggregated_updates(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    digests = _seed(Session, [b"w1", b"w2"], ["ipfs://QmAaa", "file:///data/artifacts/u1.bin"])

    def _db():
        with Session() as db:
            yield db

    app.dependency_overrides[get_db] = _db
    monkeypatch.setattr("apps.api.api.security.auth.authenticate",
                        lambda _req: AuthContext(role="read", federations=frozenset({"fed1"})))
    try:
        resp = TestClient(app).get("/rounds/fed1_round1/artifacts")
        assert resp.status_code == 200, resp.text
        rows = resp.json()["data"]
        assert [r["update_id"] for r in rows] == ["u0", "u1"]  # rejected/submitted are excluded
        assert rows[0]["artifact_hash"] == f"sha256:{digests[0]}"
        assert rows[0]["storage_uri"] == "ipfs://QmAaa" and rows[0]["ipfs_cid"] == "QmAaa"
        assert rows[1]["storage_uri"].startswith("file://") and rows[1]["ipfs_cid"] is None
    finally:
        app.dependency_overrides.clear()


def test_verify_round_resolves_ipfs_uris_through_the_gateway():
    blobs = [b"weights-a", b"weights-b", b"weights-c"]
    digests = [hashlib.sha256(b).hexdigest() for b in blobs]
    cids = [f"QmCid{i}" for i in range(3)]
    leaves = sorted(digests)
    root = MerkleTree(leaves).root_hex
    rnd = "/rounds/fed-default_round1"
    api = {
        rnd: {"data": {"merkle_root": root, "merkle_leaves": leaves}},
        f"{rnd}/artifacts": {"data": [
            {"update_id": f"u{i}", "client_id": f"c{i}", "artifact_id": f"u{i}",
             "artifact_hash": f"sha256:{digests[i]}", "storage_uri": f"ipfs://{cids[i]}", "ipfs_cid": cids[i]}
            for i in range(3)]},
    }
    gateway = {f"/ipfs/{c}": b for c, b in zip(cids, blobs, strict=True)}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_GET(self):
            if self.path in api:
                raw = json.dumps(api[self.path]).encode()
            elif self.path in gateway:
                raw = gateway[self.path]
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        r = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--round-id", "1", "--federation-id", "fed-default",
             "--api-url", base, "--api-key", "k", "--ipfs-gateway", f"{base}/ipfs"],
            capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, r.stderr
        assert r.stdout.startswith("OK round=")
    finally:
        server.shutdown()
