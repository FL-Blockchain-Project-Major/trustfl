import os

import pytest


@pytest.fixture(autouse=True)
def _default_test_environment(monkeypatch):
    if "ENVIRONMENT" not in os.environ:
        monkeypatch.setenv("ENVIRONMENT", "development")
