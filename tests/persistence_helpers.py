"""Helpers for tests that call CoordinatorPersistence directly."""

from __future__ import annotations

_HELD: list = []


def acquire_test_lease(persistence) -> None:
    """Take the coordinator lease, the way the real coordinator does at start-up.

    Every persistence mutation is fenced and refused without a lease token. The tests share one
    database, so the lease is released again after each test (see tests/conftest.py); otherwise
    it would block the next test's lease for the whole TTL.
    """
    assert persistence.acquire_lease(), "test setup could not acquire the coordinator lease"
    _HELD.append(persistence)


def release_test_leases() -> None:
    while _HELD:
        persistence = _HELD.pop()
        try:
            # Delete the lease row, not just expire it: an expired row still carries its fencing
            # token, and the next test's first lease would continue from that number.
            with persistence._session() as db:
                db.query(persistence.CoordinatorLease).filter_by(
                    federation_id=persistence.federation_id
                ).delete()
                db.commit()
        except Exception:  # noqa: BLE001 - the test may already have dropped its schema
            pass
