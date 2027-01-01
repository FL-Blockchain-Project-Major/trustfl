import os

import pytest

os.environ.setdefault("ENVIRONMENT", "development")

@pytest.fixture(autouse=True)
def _default_test_environment(monkeypatch):
    if "ENVIRONMENT" not in os.environ:
        monkeypatch.setenv("ENVIRONMENT", "development")
    # The client's production default tolerates a coordinator outage for 600 s.
    # Tests that exercise "coordinator unreachable => agent stops" rely on the
    # legacy bounded-retry behaviour, so keep the tolerance off by default and
    # let tests that cover it pass `outage_tolerance_seconds` explicitly.
    monkeypatch.setenv("FL_COORDINATOR_OUTAGE_TOLERANCE_SECONDS", "0")


@pytest.fixture(autouse=True)
def _release_test_leases():
    yield
    from tests.persistence_helpers import release_test_leases

    release_test_leases()
