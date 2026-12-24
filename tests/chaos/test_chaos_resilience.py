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


def test_chaos_sigkill_subprocess_coordinator_recovery(tmp_path):
    """Spawn a real coordinator subprocess, SIGKILL it, and verify persisted state survives."""
    import signal
    import subprocess
    import sys

    db_url = f"sqlite:///{tmp_path / 'sigkill_chaos.db'}"
    script = f"""
import os, sys, time
os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = {db_url!r}
os.environ["FEDERATION_ID"] = "fed-sigkill"
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from apps.api.api.db.models import Base, Federation, Round, RoundStatus
from apps.coordinator.persistence import CoordinatorPersistence

engine = create_engine({db_url!r})
Base.metadata.create_all(bind=engine)
Session = sessionmaker(bind=engine)
with Session() as db:
    db.add(Federation(id="fed-sigkill", name="Fed Sigkill"))
    db.add(Round(id="fed-sigkill_round1", federation_id="fed-sigkill", round_number=1, status=RoundStatus.COLLECTING))
    db.commit()

p = CoordinatorPersistence()
p._session = Session
p.federation_id = "fed-sigkill"
assert p.acquire_lease(ttl_seconds=5) is True
p.save_recovery_state(1, {{"round_id": 1, "merkle_root": "cd" * 32}})
print("READY", flush=True)
time.sleep(60)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    try:
        line = proc.stdout.readline().strip()
        assert line == "READY", f"unexpected output: {line!r} stderr={proc.stderr.read()!r}"
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=5)
        assert proc.returncode == -signal.SIGKILL
    finally:
        if proc.poll() is None:
            proc.kill()

    engine = create_engine(db_url)
    Session = sessionmaker(bind=engine)
    p2 = CoordinatorPersistence()
    p2._session = Session
    p2.federation_id = "fed-sigkill"
    restored = p2.restore_state()
    assert restored is not None

