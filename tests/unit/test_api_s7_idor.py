from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient
from apps.api.api.security.auth import AuthContext, require_permission, require_federation_access


def test_non_ascii_bearer_token_returns_401_not_500(monkeypatch):
    from starlette.requests import Request
    from apps.api.api.security.auth import authenticate
    from fastapi import HTTPException
    import pytest

    monkeypatch.setenv("API_AUTH_REQUIRED", "true")
    monkeypatch.setenv("API_READ_KEY", "secret-read-key")
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/federations/fed-a",
        "headers": [(b"authorization", "Bearer \u00e9".encode("utf-8"))],
    }
    req = Request(scope)
    with pytest.raises(HTTPException) as exc:
        authenticate(req)
    assert exc.value.status_code == 401


def test_federation_scoped_key_cannot_access_other_federation(monkeypatch):
    monkeypatch.setenv("API_AUTH_REQUIRED", "true")
    monkeypatch.setenv("API_READ_KEY", "secret-read-key")
    monkeypatch.setenv("API_READ_FEDERATIONS", "fed-a")
    app = FastAPI()

    @app.get("/federations/{federation_id}")
    def get_fed(federation_id: str, ctx: AuthContext = Depends(require_permission("read"))):
        return {"id": federation_id}

    client = TestClient(app)
    res = client.get("/federations/fed-b", headers={"Authorization": "Bearer secret-read-key"})
    assert res.status_code == 404
