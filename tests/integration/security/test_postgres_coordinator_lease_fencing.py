from __future__ import annotations

import os
import threading
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from apps.api.api.db.models import Base
from apps.coordinator.network.server import CoordinatorServer
from apps.coordinator.persistence import CoordinatorPersistence

pytestmark = pytest.mark.integration


@pytest.fixture
def postgres_lease_fixture(monkeypatch):
    database_url = os.getenv("TRUSTFL_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TRUSTFL_TEST_DATABASE_URL to run real PostgreSQL lease acceptance")

    schema = f"trustfl_lease_{uuid.uuid4().hex}"
    admin_engine = create_engine(database_url, pool_pre_ping=True)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    schema_engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
        pool_pre_ping=True,
    )
    Base.metadata.create_all(schema_engine)
    session_factory = sessionmaker(bind=schema_engine, expire_on_commit=False)
    federation_id = f"lease-{uuid.uuid4().hex[:16]}"
    monkeypatch.setenv("FL_FEDERATION_ID", federation_id)
    first = CoordinatorPersistence()
    second = CoordinatorPersistence()
    for persistence, holder in ((first, "coordinator-a"), (second, "coordinator-b")):
        persistence.SessionLocal = session_factory
        persistence.holder_id = holder

    try:
        yield session_factory, first, second, federation_id
    finally:
        schema_engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def test_postgres_takeover_rejects_delayed_writer_without_state_change(postgres_lease_fixture):
    session_factory, first, second, federation_id = postgres_lease_fixture
    assert first.acquire_lease(ttl_seconds=30)

    # Simulate A being paused until its lease expires, then B takes over.
    with session_factory() as db:
        lease = db.get(first.CoordinatorLease, federation_id)
        lease.expires_at = lease.expires_at.replace(year=2000)
        db.commit()
    assert second.acquire_lease(ttl_seconds=30)
    assert second.fencing_token == first.fencing_token + 1

    delayed_write_started = threading.Event()
    result: list[Exception] = []

    def delayed_a_write() -> None:
        delayed_write_started.set()
        try:
            first.ensure_federation(1, 1)
        except Exception as exc:  # assertion below checks the exact fencing failure
            result.append(exc)

    writer = threading.Thread(target=delayed_a_write)
    writer.start()
    assert delayed_write_started.wait(timeout=2)
    writer.join(timeout=5)
    assert not writer.is_alive()
    assert len(result) == 1
    assert "Stale coordinator fencing token" in str(result[0])
    with session_factory() as db:
        assert db.get(first.Federation, federation_id) is None


def test_postgres_renewal_failure_fences_coordinator_immediately(postgres_lease_fixture):
    _session_factory, first, _second, _federation_id = postgres_lease_fixture
    assert first.acquire_lease(ttl_seconds=1)
    fenced = threading.Event()
    server = CoordinatorServer.__new__(CoordinatorServer)
    server.persistence = first
    server.state = SimpleNamespace(fence_lease_loss=fenced.set)
    server._stop_event = threading.Event()
    def renewal_fails(**_kwargs):
        return False

    first.acquire_lease = renewal_fails

    thread = threading.Thread(target=server._lease_renewal_loop, daemon=True)
    thread.start()
    assert fenced.wait(timeout=2)
    server._stop_event.set()
    thread.join(timeout=2)
