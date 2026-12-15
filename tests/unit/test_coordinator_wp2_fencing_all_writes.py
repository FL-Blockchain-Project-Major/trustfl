import pytest

from apps.coordinator.persistence import CoordinatorPersistence


def test_all_state_mutating_persistence_methods_reject_stale_fencing_token(monkeypatch, tmp_path):
    """SQLite-backed substitute verifying every mutating method enforces assert_fencing_token."""
    db_path = tmp_path / "fencing.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")

    from apps.api.api.db.session import create_all_tables

    create_all_tables()
    p1 = CoordinatorPersistence()
    p1.holder_id = "coord-1"
    assert p1.acquire_lease(ttl_seconds=30) is True
    assert p1.fencing_token == 1

    # Simulate another coordinator taking over with fencing_token = 2
    with p1._session() as db:
        row = db.query(p1.CoordinatorLease).filter(p1.CoordinatorLease.federation_id == p1.federation_id).one()
        row.holder_id = "coord-2"
        row.fencing_token = 2
        db.commit()

    mutators = [
        lambda: p1.ensure_federation(1, 1),
        lambda: p1.register_client("c1", "pk", {}),
        lambda: p1.heartbeat("c1"),
        lambda: p1.start_round(1, "v1"),
        lambda: p1.transition_round(1, {"ACTIVE"}, "VALIDATING"),
        lambda: p1.record_update("u1", 1, "c1", "n1", "h1", "uri", 1, {}, "VALID"),
        lambda: p1.enqueue_blockchain_event("ev1", "SUBMIT", {}),
        lambda: p1.claim_blockchain_events(1),
        lambda: p1.mark_blockchain_retry("ev1", "err"),
        lambda: p1.mark_blockchain_submitted("ev1", "0x1"),
        lambda: p1.mark_blockchain_processed("ev1", "0x1"),
        lambda: p1.mark_update_verified("u1"),
        lambda: p1.rollback_unsubmitted_update("u1"),
        lambda: p1.record_aggregation("u1"),
        lambda: p1.record_rejection("u1", 1, "c1", "n1", "h1", "BAD"),
        lambda: p1.record_global_model(1, "v1", "h1", "uri"),
        lambda: p1.complete_round(1),
        lambda: p1.finalize_round(1),
        lambda: p1.save_recovery_state(1, {}),
        lambda: p1.fail_round(1),
    ]
    for fn in mutators:
        with pytest.raises(RuntimeError, match="Stale coordinator fencing token"):
            fn()
