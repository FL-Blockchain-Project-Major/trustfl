from fastapi.testclient import TestClient

from apps.api.main import app


def test_security_headers_present_and_docs_disabled_in_prod():
    client = TestClient(app)
    res = client.get("/health/live")
    assert "strict-transport-security" in res.headers
    assert "content-security-policy" in res.headers
    assert "permissions-policy" in res.headers
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
