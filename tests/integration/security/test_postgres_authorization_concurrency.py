from __future__ import annotations

import base64
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from apps.api.api.db.models import (
    Base,
    Client,
    ClientLifecycleStatus,
    Federation,
    FederationStatus,
)
from apps.api.api.schemas.clients import ClientRegister
from apps.api.api.security.auth import AuthContext
from apps.api.api.services.client_service import ClientService
from apps.coordinator.network.request_auth import body_sha256_hex, build_request_signature_payload
from apps.coordinator.network.server import CoordinatorState
from apps.coordinator.persistence import CoordinatorPersistence
from packages.crypto.trustfl_crypto.keys import ClientIdentity
from tests.persistence_helpers import acquire_test_lease

pytestmark = pytest.mark.integration


@pytest.fixture
def postgres_authorization_fixture(monkeypatch):
    database_url = os.getenv("TRUSTFL_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TRUSTFL_TEST_DATABASE_URL to run real PostgreSQL concurrency acceptance")

    schema = f"trustfl_test_{uuid.uuid4().hex}"
    admin_engine = create_engine(database_url, pool_pre_ping=True)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    schema_engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
        pool_size=8,
        max_overflow=4,
        pool_pre_ping=True,
    )
    Base.metadata.create_all(schema_engine)
    session_factory = sessionmaker(bind=schema_engine, expire_on_commit=False)

    federation_id = f"auth-{uuid.uuid4().hex[:16]}"
    identity = ClientIdentity.generate("postgres-client")
    with session_factory() as db:
        db.add(
            Federation(
                id=federation_id,
                name="PostgreSQL authorization acceptance",
                status=FederationStatus.ACTIVE,
                min_clients=1,
                max_rounds=2,
            )
        )
        db.add(
            Client(
                id=identity.client_id,
                federation_id=federation_id,
                public_key_b64=identity.public_key_b64,
                is_active=True,
                lifecycle_status=ClientLifecycleStatus.ACTIVE,
                key_version=1,
            )
        )
        db.commit()

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("FL_FEDERATION_ID", federation_id)
    persistence = CoordinatorPersistence()
    persistence.SessionLocal = session_factory
    acquire_test_lease(persistence)
    state = CoordinatorState(
        min_clients=1,
        num_rounds=2,
        persistence=persistence,
        require_signatures=True,
        require_zkp=False,
    )
    state.registered_clients[identity.client_id] = {
        "status": "ONLINE",
        "lifecycle": "ACTIVE",
        "pubkey": identity.public_key_b64,
    }
    state.key_registry.register(identity.client_id, identity.public_key_b64)

    try:
        yield session_factory, persistence, state, identity, federation_id
    finally:
        schema_engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def _signed_status_request(identity: ClientIdentity, nonce: str) -> tuple[str, str, str]:
    timestamp = str(int(time.time()))
    message = build_request_signature_payload("GET", "/status", timestamp, nonce, body_sha256_hex(b""))
    signature = base64.b64encode(identity.sign(message)).decode("ascii")
    return timestamp, nonce, signature


def test_postgres_row_lock_serializes_suspension_and_requests(postgres_authorization_fixture):
    session_factory, persistence, state, identity, _ = postgres_authorization_fixture
    lock_acquired = threading.Event()
    release_lock = threading.Event()

    def hold_authorization_lock():
        with persistence.authorized_client(identity.client_id) as authorization:
            assert authorization and authorization.active
            lock_acquired.set()
            assert release_lock.wait(timeout=10)

    def suspend_client():
        with session_factory() as db:
            return ClientService(db).set_lifecycle(
                identity.client_id,
                ClientLifecycleStatus.SUSPENDED,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        authorization_future = executor.submit(hold_authorization_lock)
        assert lock_acquired.wait(timeout=5)
        suspension_future = executor.submit(suspend_client)
        try:
            time.sleep(0.25)
            assert not suspension_future.done(), "suspension must wait for the active row lock"
        finally:
            release_lock.set()
        authorization_future.result(timeout=5)
        suspended = suspension_future.result(timeout=5)

    assert suspended.lifecycle_status == ClientLifecycleStatus.SUSPENDED
    timestamp, nonce, signature = _signed_status_request(identity, "after-suspension")
    assert not state.verify_request_proof(
        identity.client_id, "GET", "/status", timestamp, nonce, signature
    )
    with pytest.raises(PermissionError):
        persistence.register_client(identity.client_id, identity.public_key_b64, {})


def test_postgres_rotation_revokes_old_key_and_persists_replay_state(
    postgres_authorization_fixture,
):
    session_factory, persistence, state, old_identity, _ = postgres_authorization_fixture
    timestamp, nonce, signature = _signed_status_request(old_identity, "restart-replay")
    assert state.verify_request_proof(
        old_identity.client_id, "GET", "/status", timestamp, nonce, signature
    )

    restarted_state = CoordinatorState(
        min_clients=1,
        num_rounds=2,
        persistence=persistence,
        require_signatures=True,
        require_zkp=False,
    )
    restarted_state.registered_clients[old_identity.client_id] = {
        "status": "ONLINE",
        "lifecycle": "ACTIVE",
        "pubkey": old_identity.public_key_b64,
    }
    restarted_state.key_registry.register(old_identity.client_id, old_identity.public_key_b64)
    assert not restarted_state.verify_request_proof(
        old_identity.client_id, "GET", "/status", timestamp, nonce, signature
    )

    new_identity = ClientIdentity.generate(old_identity.client_id)
    with session_factory() as db:
        client = ClientService(db).rotate_public_key(
            old_identity.client_id,
            new_identity.public_key_b64,
        )
        assert client.lifecycle_status == ClientLifecycleStatus.PENDING
        ClientService(db).set_lifecycle(old_identity.client_id, ClientLifecycleStatus.ACTIVE)

    old_timestamp, old_nonce, old_signature = _signed_status_request(
        old_identity, "after-key-rotation"
    )
    assert not restarted_state.verify_request_proof(
        old_identity.client_id, "GET", "/status", old_timestamp, old_nonce, old_signature
    )


def test_postgres_concurrent_idempotent_enrollment_returns_one_identity(
    postgres_authorization_fixture,
):
    session_factory, _, _, _, federation_id = postgres_authorization_fixture
    identity = ClientIdentity.generate("concurrent-enrollment")
    payload = ClientRegister(
        id=identity.client_id,
        federation_id=federation_id,
        public_key_b64=identity.public_key_b64,
    )
    context = AuthContext(role="write", federations=frozenset({federation_id}))
    ready_to_insert = threading.Barrier(2)

    def enroll():
        with session_factory() as db:
            service = ClientService(db)
            original_lookup = service.repo.get_by_public_key
            first_lookup = True

            def synchronized_lookup(public_key_b64):
                nonlocal first_lookup
                result = original_lookup(public_key_b64)
                if first_lookup:
                    first_lookup = False
                    ready_to_insert.wait(timeout=5)
                return result

            service.repo.get_by_public_key = synchronized_lookup
            return service.register(payload, context)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(enroll)
        second = executor.submit(enroll)
        clients = [first.result(timeout=10), second.result(timeout=10)]

    assert {client.id for client in clients} == {identity.client_id}
    with session_factory() as db:
        assert db.query(Client).filter(Client.id == identity.client_id).count() == 1


def test_postgres_concurrent_duplicate_key_enrollment_conflicts(
    postgres_authorization_fixture,
):
    session_factory, _, _, _, federation_id = postgres_authorization_fixture
    identity = ClientIdentity.generate("duplicate-key")
    context = AuthContext(role="write", federations=frozenset({federation_id}))
    ready_to_insert = threading.Barrier(2)

    def enroll(client_id: str):
        with session_factory() as db:
            service = ClientService(db)
            original_lookup = service.repo.get_by_public_key
            first_lookup = True

            def synchronized_lookup(public_key_b64):
                nonlocal first_lookup
                result = original_lookup(public_key_b64)
                if first_lookup:
                    first_lookup = False
                    ready_to_insert.wait(timeout=5)
                return result

            service.repo.get_by_public_key = synchronized_lookup
            try:
                return service.register(
                    ClientRegister(
                        id=client_id,
                        federation_id=federation_id,
                        public_key_b64=identity.public_key_b64,
                    ),
                    context,
                )
            except HTTPException as exc:
                return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(enroll, ("duplicate-a", "duplicate-b")))

    assert sum(not isinstance(result, HTTPException) for result in results) == 1
    assert [result.status_code for result in results if isinstance(result, HTTPException)] == [
        409
    ]
