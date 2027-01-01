import os

import pytest

os.environ.setdefault("ENVIRONMENT", "development")

@pytest.fixture(autouse=True)
def _default_test_environment(monkeypatch):
    if "ENVIRONMENT" not in os.environ:
        monkeypatch.setenv("ENVIRONMENT", "development")


@pytest.fixture(autouse=True)
def _release_test_leases():
    yield
    from tests.persistence_helpers import release_test_leases

    release_test_leases()
