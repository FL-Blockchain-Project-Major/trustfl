"""Tests for update status AGGREGATED persistence transition."""

import uuid

import pytest

from apps.api.api.db.models import Base, Round, Update, UpdateStatus
from apps.api.api.db.session import SessionLocal, engine
from apps.coordinator.persistence import CoordinatorPersistence
from tests.persistence_helpers import acquire_test_lease


@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    persistence = CoordinatorPersistence()
    # Ensure parent Federation record exists
    persistence.ensure_federation(min_clients=2, max_rounds=10)
    yield
    Base.metadata.drop_all(bind=engine)


def test_coordinator_persistence_record_aggregation():
    persistence = CoordinatorPersistence()
    acquire_test_lease(persistence)
    # Use a unique update_id per test run to avoid cross-test collisions.
    update_id = f"test_update_agg_{uuid.uuid4().hex[:8]}"
    round_id = f"{persistence.federation_id}_round1"

    with SessionLocal() as db:
        # Ensure parent Round record exists before creating Update
        rnd = Round(
            id=round_id,
            federation_id=persistence.federation_id,
            round_number=1,
        )
        db.add(rnd)

        # Create a submitted / verified update
        upd = Update(
            id=update_id,
            round_id=round_id,
            client_id="client_001",
            status=UpdateStatus.VERIFIED,
        )
        db.add(upd)
        db.commit()

    # Call record_aggregation
    persistence.record_aggregation(update_id)

    with SessionLocal() as db:
        saved = db.get(Update, update_id)
        assert saved is not None
        assert saved.status == UpdateStatus.AGGREGATED
