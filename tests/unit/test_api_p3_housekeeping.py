import importlib

from fastapi.testclient import TestClient


def test_security_headers_present_and_docs_disabled_in_prod(monkeypatch):
    import apps.api.main as api_main
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://dashboard.example.com")
    prod = importlib.reload(api_main)
    try:
        client = TestClient(prod.app)
        res = client.get("/health/live")
        assert "strict-transport-security" in res.headers
        assert "content-security-policy" in res.headers
        assert "permissions-policy" in res.headers
        assert client.get("/docs").status_code in (401, 404)
        assert client.get("/openapi.json").status_code in (401, 404)
    finally:
        monkeypatch.setenv("ENVIRONMENT", "development")
        importlib.reload(api_main)
