from __future__ import annotations

import json
import os

os.environ.setdefault("ENVIRONMENT", "development")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from apps.api.api.db.models import (
    Base,
    Client,
    Federation,
    Round,
    RoundStatus,
    Update,
    UpdateStatus,
)
from apps.api.api.db.session import get_db
from apps.api.api.security.auth import AuthContext
from apps.api.main import app
from apps.coordinator.persistence import CoordinatorPersistence
from packages.crypto.trustfl_crypto.merkle import MerkleTree


def test_merkle_tree_odd_and_duplicate_by_index():
    items = ["b", "a", "b"]
    tree = MerkleTree(items)
    assert len(tree.leaves) == 3
    p0 = tree.get_proof_by_index(0)
    p1 = tree.get_proof_by_index(1)
    p2 = tree.get_proof_by_index(2)
    assert MerkleTree.verify_proof(tree.leaves[0], p0, tree.root_hex) is True
    assert MerkleTree.verify_proof(tree.leaves[1], p1, tree.root_hex) is True
    assert MerkleTree.verify_proof(tree.leaves[2], p2, tree.root_hex) is True
    assert MerkleTree.verify_proof(b"tampered", p0, tree.root_hex) is False


def test_persistence_finalize_round_stores_merkle_root_and_leaves(tmp_path, monkeypatch):
    db_url = f"sqlite:///{tmp_path / 'coord.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("FEDERATION_ID", "fed1")
    engine = create_engine(db_url)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add(Federation(id="fed1", name="Fed 1"))
        db.add(Round(id="fed1_round1", federation_id="fed1", round_number=1, status=RoundStatus.COMMITTING))
        db.commit()

    p = CoordinatorPersistence()
    p._session = Session
    p.federation_id = "fed1"
    assert p.acquire_lease(ttl_seconds=60) is True
    leaves = ["hash_a", "hash_b", "hash_c"]
    root = MerkleTree(leaves).root_hex
    p.finalize_round(1, merkle_root=root, merkle_leaves=leaves)

    with Session() as db:
        rnd = db.get(Round, "fed1_round1")
        assert rnd is not None
        assert rnd.status == RoundStatus.FINALIZED
        assert rnd.merkle_root == root
        assert json.loads(rnd.merkle_leaves) == sorted(leaves)


def test_api_get_round_and_inclusion_proof_with_tenant_scoping(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    leaves = ["hash_a", "hash_b", "hash_c"]
    tree = MerkleTree(leaves)

    with Session() as db:
        db.add(Federation(id="fed1", name="Fed 1"))
        db.add(Federation(id="fed2", name="Fed 2"))
        db.add(Client(id="c1", federation_id="fed1", public_key_b64="pk1"))
        db.add(
            Round(
                id="fed1_round1",
                federation_id="fed1",
                round_number=1,
                status=RoundStatus.FINALIZED,
                merkle_root=tree.root_hex,
                merkle_leaves=json.dumps(sorted(leaves)),
            )
        )
        db.add(
            Update(
                id="u1",
                round_id="fed1_round1",
                client_id="c1",
                status=UpdateStatus.AGGREGATED,
                artifact_hash="hash_b",
            )
        )
        db.commit()

    def _override_db():
        with Session() as db:
            yield db

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(
        "apps.api.api.security.auth.authenticate",
        lambda _req: AuthContext(role="read", federations=frozenset({"fed1"})),
    )
    try:
        client = TestClient(app)
        resp = client.get("/rounds/fed1_round1")
        assert resp.status_code == 200
        assert resp.json()["data"]["merkle_root"] == tree.root_hex

        proof_resp = client.get("/rounds/fed1_round1/updates/c1/proof")
        assert proof_resp.status_code == 200
        pdata = proof_resp.json()["data"]
        assert pdata["merkle_root"] == tree.root_hex
        assert pdata["leaf_hash"] == "hash_b"
        assert pdata["verified"] is True

        # Cross-tenant access must be denied
        monkeypatch.setattr(
            "apps.api.api.security.auth.authenticate",
            lambda _req: AuthContext(role="read", federations=frozenset({"fed2"})),
        )
        assert client.get("/rounds/fed1_round1").status_code == 404
        assert client.get("/rounds/fed1_round1/updates/c1/proof").status_code == 404
    finally:
        app.dependency_overrides.clear()
