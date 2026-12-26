from __future__ import annotations

import base64
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.api.api.db.models import (
    Base,
    Client,
    ClientLifecycleStatus,
    Federation,
    FederationStatus,
)
from apps.api.api.services.client_service import ClientService
from apps.coordinator.network.request_auth import body_sha256_hex, build_request_signature_payload
from apps.coordinator.network.server import CoordinatorState, _Handler, _wire_message
from apps.coordinator.persistence import CoordinatorPersistence
from packages.crypto.trustfl_crypto.keys import ClientIdentity


@pytest.fixture
def authorization_fixture(tmp_path, monkeypatch):
    database_path = tmp_path / "authorization.sqlite"
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("FL_FEDERATION_ID", "auth-federation")

    identity = ClientIdentity.generate("auth-client")
    with session_factory() as db:
        db.add(
            Federation(
                id="auth-federation",
                name="Authorization tests",
                status=FederationStatus.ACTIVE,
                min_clients=1,
                max_rounds=2,
            )
        )
        db.add(
            Client(
                id="auth-client",
                federation_id="auth-federation",
                public_key_b64=identity.public_key_b64,
                is_active=True,
                lifecycle_status=ClientLifecycleStatus.ACTIVE,
                key_version=1,
            )
        )
        db.commit()

    persistence = CoordinatorPersistence()
    persistence.SessionLocal = session_factory
    assert persistence.acquire_lease()
    state = CoordinatorState(
        min_clients=1,
        num_rounds=2,
        persistence=persistence,
        require_signatures=True,
        require_zkp=False,
    )
    yield session_factory, persistence, state, identity
    engine.dispose()


def _request_proof(identity: ClientIdentity, nonce: str) -> tuple[str, str, str]:
    timestamp = str(int(time.time()))
    message = build_request_signature_payload("GET", "/status", timestamp, nonce, body_sha256_hex(b""))
    signature = base64.b64encode(identity.sign(message)).decode("ascii")
    return timestamp, nonce, signature


def test_suspension_and_revocation_immediately_reject_cached_client_keys(
    authorization_fixture,
):
    session_factory, _, state, identity = authorization_fixture

    for lifecycle in (ClientLifecycleStatus.SUSPENDED, ClientLifecycleStatus.REVOKED):
        with session_factory() as db:
            row = db.get(Client, identity.client_id)
            row.lifecycle_status = lifecycle
            row.is_active = False
            db.commit()

        timestamp, nonce, signature = _request_proof(identity, f"nonce-{lifecycle.value}")
        assert not state.verify_request_proof(
            identity.client_id, "GET", "/status", timestamp, nonce, signature
        )
        assert state.key_registry.get(identity.client_id) is None

        restarted_state = CoordinatorState(
            min_clients=1,
            num_rounds=2,
            persistence=authorization_fixture[1],
            require_signatures=True,
            require_zkp=False,
        )
        restarted_state.registered_clients[identity.client_id] = {
            "status": "ONLINE",
            "lifecycle": "ACTIVE",
            "pubkey": identity.public_key_b64,
        }
        restarted_state.key_registry.register(identity.client_id, identity.public_key_b64)
        restarted_timestamp, restarted_nonce, restarted_signature = _request_proof(
            identity, f"restart-{lifecycle.value}"
        )
        assert not restarted_state.verify_request_proof(
            identity.client_id,
            "GET",
            "/status",
            restarted_timestamp,
            restarted_nonce,
            restarted_signature,
        )


def test_missing_authoritative_record_deactivates_cached_identity(authorization_fixture):
    session_factory, _, state, identity = authorization_fixture
    with session_factory() as db:
        db.delete(db.get(Client, identity.client_id))
        db.commit()

    timestamp, nonce, signature = _request_proof(identity, "missing-client-record")
    assert not state.verify_request_proof(
        identity.client_id, "GET", "/status", timestamp, nonce, signature
    )
    assert state.key_registry.get(identity.client_id) is None


def test_expired_key_is_rejected(authorization_fixture):
    session_factory, _, state, identity = authorization_fixture
    with session_factory() as db:
        row = db.get(Client, identity.client_id)
        row.key_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()

    timestamp, nonce, signature = _request_proof(identity, "expired-client-key")
    assert not state.verify_request_proof(
        identity.client_id, "GET", "/status", timestamp, nonce, signature
    )
    assert state.key_registry.get(identity.client_id) is None


def test_key_rotation_requires_activation_and_re_registration(authorization_fixture, monkeypatch):
    session_factory, persistence, state, old_identity = authorization_fixture
    new_identity = ClientIdentity.generate(old_identity.client_id)

    with session_factory() as db:
        service = ClientService(db)
        client = service.rotate_public_key(old_identity.client_id, new_identity.public_key_b64)
        assert client.lifecycle_status == ClientLifecycleStatus.PENDING

    old_timestamp, old_nonce, old_signature = _request_proof(old_identity, "stale-key-before")
    assert not state.verify_request_proof(
        old_identity.client_id, "GET", "/status", old_timestamp, old_nonce, old_signature
    )
    assert state.key_registry.get(old_identity.client_id) is None

    with session_factory() as db:
        ClientService(db).set_lifecycle(old_identity.client_id, ClientLifecycleStatus.ACTIVE)

    registration_nonce = "new-key-enrollment-proof"
    registration_signature = base64.b64encode(
        new_identity.sign(
            _wire_message(
                "trustfl-registration-v1",
                new_identity.client_id,
                new_identity.public_key_b64,
                registration_nonce,
            )
        )
    ).decode("ascii")
    monkeypatch.setenv(
        "COORDINATOR_ENROLLMENT_ALLOWLIST",
        '{"auth-client":"old-public-key-is-an-ID-approval-only"}',
    )
    handler = object.__new__(_Handler)
    handler.state = state
    assert handler._registration_authorized(
        {
            "client_id": new_identity.client_id,
            "capabilities": {
                "pubkey": new_identity.public_key_b64,
                "registration_nonce": registration_nonce,
                "registration_signature": registration_signature,
            },
        }
    )
    assert state.register_client(
        new_identity.client_id,
        {
            "pubkey": new_identity.public_key_b64,
            "registration_nonce": registration_nonce,
        },
    )
    assert state.key_registry.get(new_identity.client_id) is not None

    old_timestamp, old_nonce, old_signature = _request_proof(old_identity, "stale-key-after")
    assert not state.verify_request_proof(
        old_identity.client_id, "GET", "/status", old_timestamp, old_nonce, old_signature
    )
    new_timestamp, new_nonce, new_signature = _request_proof(new_identity, "current-key")
    assert state.verify_request_proof(
        new_identity.client_id, "GET", "/status", new_timestamp, new_nonce, new_signature
    )

    restarted_state = CoordinatorState(
        min_clients=1,
        num_rounds=2,
        persistence=persistence,
        require_signatures=True,
        require_zkp=False,
    )
    new_timestamp, new_nonce, new_signature = _request_proof(new_identity, "restart-current-key")
    assert restarted_state.verify_request_proof(
        new_identity.client_id,
        "GET",
        "/status",
        new_timestamp,
        new_nonce,
        new_signature,
    )
    restarted_state.registered_clients[old_identity.client_id] = {
        "status": "ONLINE",
        "lifecycle": "ACTIVE",
        "pubkey": old_identity.public_key_b64,
    }
    restarted_state.key_registry.register(old_identity.client_id, old_identity.public_key_b64)
    restart_timestamp, restart_nonce, restart_signature = _request_proof(
        old_identity, "restart-stale"
    )
    assert not restarted_state.verify_request_proof(
        old_identity.client_id,
        "GET",
        "/status",
        restart_timestamp,
        restart_nonce,
        restart_signature,
    )


def test_key_rotation_rejects_invalid_and_duplicate_keys(authorization_fixture):
    session_factory, _, _, identity = authorization_fixture
    other_identity = ClientIdentity.generate("other-client")
    with session_factory() as db:
        db.add(
            Client(
                id=other_identity.client_id,
                federation_id="auth-federation",
                public_key_b64=other_identity.public_key_b64,
                is_active=True,
                lifecycle_status=ClientLifecycleStatus.ACTIVE,
                key_version=1,
            )
        )
        db.commit()

        service = ClientService(db)
        with pytest.raises(HTTPException) as invalid:
            service.rotate_public_key(identity.client_id, base64.b64encode(b"invalid").decode())
        assert invalid.value.status_code == 422

        with pytest.raises(HTTPException) as duplicate:
            service.rotate_public_key(identity.client_id, other_identity.public_key_b64)
        assert duplicate.value.status_code == 409


def test_authorization_database_errors_fail_closed(authorization_fixture, monkeypatch):
    _, persistence, state, identity = authorization_fixture

    def unavailable(_client_id):
        raise OSError("database unavailable")

    monkeypatch.setattr(persistence, "authorized_client", unavailable)
    timestamp, nonce, signature = _request_proof(identity, "database-error")
    assert not state.verify_request_proof(
        identity.client_id, "GET", "/status", timestamp, nonce, signature
    )


def test_concurrent_replay_of_one_signed_request_only_authorizes_once(authorization_fixture):
    _, _, state, identity = authorization_fixture
    timestamp, nonce, signature = _request_proof(identity, "concurrent-replay")

    def verify() -> bool:
        return state.verify_request_proof(
            identity.client_id, "GET", "/status", timestamp, nonce, signature
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _: verify(), range(8)))

    assert sum(results) == 1


def test_update_holds_authorization_lock_through_durable_side_effects(
    authorization_fixture,
):
    _, persistence, state, identity = authorization_fixture
    lock_state = {"held": False}
    original_authorized_client = persistence.authorized_client

    @contextmanager
    def tracked_authorization(client_id):
        with original_authorized_client(client_id) as authorization:
            lock_state["held"] = True
            try:
                yield authorization
            finally:
                lock_state["held"] = False

    class TrackingPersistence:
        def __getattr__(self, name):
            return getattr(persistence, name)

        def authorized_client(self, client_id):
            return tracked_authorization(client_id)

        def record_update(self, *_args, **_kwargs):
            assert lock_state["held"]

    class TrackingStorage:
        def save_artifact(self, *_args):
            assert lock_state["held"]
            return SimpleNamespace(
                uri="file://update",
                sha256_hash="sha256:test",
            )

    state.persistence = TrackingPersistence()
    state.storage_client = TrackingStorage()
    state.require_signatures = False
    state.current_round = 1
    state._round_active = True
    state.global_parameters = [[0.0]]
    state.registered_clients[identity.client_id] = {
        "status": "ONLINE",
        "lifecycle": "ACTIVE",
        "pubkey": identity.public_key_b64,
    }
    state.key_registry.register(identity.client_id, identity.public_key_b64)
    state._save_recovery_locked = lambda: None

    assert state.submit_update(
        identity.client_id,
        1,
        [[1.0]],
        1,
        {},
        metadata={"nonce": "lock-held-update", "artifact_hash": "sha256:test"},
        defer_aggregation=True,
    )
    assert not lock_state["held"]
