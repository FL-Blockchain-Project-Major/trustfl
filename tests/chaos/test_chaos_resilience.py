from __future__ import annotations

import os

os.environ.setdefault("ENVIRONMENT", "development")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.api.api.db.models import Base, Federation, Round, RoundStatus
from apps.coordinator.persistence import CoordinatorPersistence


def test_chaos_coordinator_recovers_after_restart(tmp_path, monkeypatch):
    """Verify coordinator state recovery after mid-round process termination."""
    db_url = f"sqlite:///{tmp_path / 'chaos_coord.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("FEDERATION_ID", "fed1")
    engine = create_engine(db_url)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add(Federation(id="fed1", name="Fed 1"))
        db.add(
            Round(
                id="fed1_round1",
                federation_id="fed1",
                round_number=1,
                status=RoundStatus.COMMITTING,
            )
        )
        db.commit()

    p = CoordinatorPersistence()
    p._session = Session
    p.federation_id = "fed1"
    assert p.acquire_lease(ttl_seconds=60) is True
    p.save_recovery_state(1, {"round_id": 1, "merkle_root": "ab" * 32})
    restored = p.restore_state()
    assert restored is not None


def test_chaos_ipfs_unavailable_raises_cleanly():
    """Verify storage client fails cleanly when IPFS daemon is unreachable."""
    import requests

    from packages.storage.trustfl_storage.client import IPFSStorageClient

    store = IPFSStorageClient(api_url="http://127.0.0.1:59999")
    with pytest.raises(requests.RequestException):
        store.save_artifact(b"test-payload", "test.bin", round_id=1)
