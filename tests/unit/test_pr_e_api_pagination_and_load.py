from __future__ import annotations

from fastapi.testclient import TestClient

from apps.api.api.db.models import Base
from apps.api.api.db.session import engine
from apps.api.main import app


def test_list_endpoints_enforce_pagination_cap(monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("API_AUTH_REQUIRED", "true")
    monkeypatch.setenv("API_READ_KEY", "read-secret")
    monkeypatch.setenv("API_ADMIN_KEY", "admin-secret")
    client = TestClient(app)
    headers = {"Authorization": "Bearer read-secret"}

    assert client.get("/federations/?limit=201", headers=headers).status_code == 422
    assert client.get("/federations/?limit=0", headers=headers).status_code == 422
    assert client.get("/federations/?limit=50", headers=headers).status_code == 200

    assert client.get("/blockchain/transactions/public?limit=201", headers=headers).status_code == 422
    assert client.get("/blockchain/transactions/public?limit=50", headers=headers).status_code == 200

    admin_headers = {"Authorization": "Bearer admin-secret"}
    assert client.get("/blockchain/transactions?limit=201", headers=admin_headers).status_code == 422
    assert client.get("/blockchain/transactions?limit=50", headers=admin_headers).status_code == 200
