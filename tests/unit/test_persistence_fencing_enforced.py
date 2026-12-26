"""A coordinator that never acquired the lease must not be able to write.

Every persistence mutation is fenced. A persistence object without a fencing token used to be
let through silently; it is now refused, and only ``ensure_federation`` may run without a token
because the lease row has a foreign key to the federation (it must exist before the lease can).
"""

from __future__ import annotations

import uuid

import pytest

from apps.api.api.db.models import Base
from apps.api.api.db.session import engine
from apps.coordinator.persistence import CoordinatorPersistence
from tests.persistence_helpers import acquire_test_lease

MISSING_TOKEN = "Missing coordinator fencing token"


@pytest.fixture(autouse=True)
def _fresh_schema(monkeypatch):
    monkeypatch.setenv("FL_FEDERATION_ID", f"fed-fence-{uuid.uuid4().hex[:8]}")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


MUTATIONS = {
    "register_client": lambda p: p.register_client("c1", "pub", {}),
    "heartbeat": lambda p: p.heartbeat("c1"),
    "start_round": lambda p: p.start_round(1, "v1"),
    "transition_round": lambda p: p.transition_round(1, {"COLLECTING"}, "VALIDATING"),
    "record_update": lambda p: p.record_update(
        update_id="u1",
        client_id="c1",
        round_number=1,
        artifact_uri=None,
        artifact_hash="sha256:" + "a" * 64,
        num_examples=1,
        metrics={},
        nonce="n1",
    ),
    "enqueue_blockchain_event": lambda p: p.enqueue_blockchain_event("ROUND_COMMIT", "k1", {}),
    "mark_update_verified": lambda p: p.mark_update_verified("u1"),
    "record_aggregation": lambda p: p.record_aggregation("u1"),
    "rollback_unsubmitted_update": lambda p: p.rollback_unsubmitted_update("u1"),
    "complete_round": lambda p: p.complete_round(1),
    "fail_round": lambda p: p.fail_round(1),
    "save_recovery_state": lambda p: p.save_recovery_state(1, {}),
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_every_mutation_is_refused_without_the_lease(name):
    persistence = CoordinatorPersistence()
    persistence.ensure_federation(min_clients=1, max_rounds=1)
    with pytest.raises(RuntimeError, match=MISSING_TOKEN):
        MUTATIONS[name](persistence)


def test_only_the_federation_bootstrap_may_run_without_the_lease():
    persistence = CoordinatorPersistence()
    # Must not raise: the federation has to exist before the lease can be acquired.
    persistence.ensure_federation(min_clients=1, max_rounds=1)
    assert getattr(persistence, "fencing_token", None) is None
    assert persistence.acquire_lease() is True
    assert persistence.fencing_token == 1
    persistence.release_lease()


def test_mutations_work_once_the_lease_is_held():
    persistence = CoordinatorPersistence()
    persistence.ensure_federation(min_clients=1, max_rounds=1)
    acquire_test_lease(persistence)
    persistence.register_client("c1", "pub", {})
    persistence.start_round(1, "v1")
