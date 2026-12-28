"""Dashboard hand-off for Google sign-in: fixed post-login redirect and /auth/oidc/session."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from apps.api.api.db.models import Base
from apps.api.api.db.session import engine
from apps.api.main import app
from tests.unit import test_pr_b_oidc_flow as _flow

_start_login = _flow._start_login
# Re-use the mock Google server fixture from the existing OIDC flow tests.
mock_google = _flow.mock_google


def _claims(nonce: str, email: str = "admin@example.com", sub: str = "sub-handoff") -> dict:
    return {
        "iss": "https://accounts.google.com",
        "aud": "test-client-id",
        "sub": sub,
        "email": email,
        "email_verified": True,
        "nonce": nonce,
        "exp": time.time() + 300,
    }


def _login(client: TestClient, mock_google, email: str = "admin@example.com"):
    state_val, nonce_val = _start_login(client)
    mock_google["claims"] = _claims(nonce_val, email=email, sub=f"sub-{email}")
    return client.get(f"/auth/oidc/callback?code=c&state={state_val}", follow_redirects=False)


def test_callback_redirects_to_configured_dashboard_url(mock_google, monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("OIDC_POST_LOGIN_URL", "http://localhost:3000/rounds")
    client = TestClient(app)
    cb = _login(client, mock_google)
    assert cb.status_code == 302
    assert cb.headers["location"] == "http://localhost:3000/rounds"
    assert "trustfl_oidc_session" in cb.headers.get("set-cookie", "")
    assert client.get("/auth/oidc/session").json()["role"] == "admin"


def test_callback_keeps_json_without_post_login_url(mock_google, monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.delenv("OIDC_POST_LOGIN_URL", raising=False)
    cb = _login(TestClient(app), mock_google)
    assert cb.status_code == 200
    assert cb.json() == {"status": "ok", "role": "admin"}


def test_post_login_url_ignores_unsafe_values(mock_google, monkeypatch):
    Base.metadata.create_all(bind=engine)
    for bad in ("javascript:alert(1)", "//evil.example/path", "/relative", "ftp://host/x"):
        monkeypatch.setenv("OIDC_POST_LOGIN_URL", bad)
        cb = _login(TestClient(app), mock_google)
        assert cb.status_code == 200, bad
        assert cb.json()["role"] == "admin"


def test_redirect_target_cannot_be_chosen_by_the_request(mock_google, monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("OIDC_POST_LOGIN_URL", "http://localhost:3000/rounds")
    client = TestClient(app)
    state_val, nonce_val = _start_login(client)
    mock_google["claims"] = _claims(nonce_val)
    cb = client.get(
        f"/auth/oidc/callback?code=c&state={state_val}&next=https://evil.example&redirect=https://evil.example",
        follow_redirects=False,
    )
    assert cb.headers["location"] == "http://localhost:3000/rounds"


@pytest.mark.usefixtures("mock_google")
def test_session_endpoint_requires_a_valid_session():
    Base.metadata.create_all(bind=engine)
    anonymous = TestClient(app)
    assert anonymous.get("/auth/oidc/session").status_code == 401

    forged = TestClient(app)
    forged.cookies.set("trustfl_oidc_session", "not-a-real-token")
    assert forged.get("/auth/oidc/session").status_code == 401


def test_session_endpoint_reports_role_and_honours_logout(mock_google):
    Base.metadata.create_all(bind=engine)
    client = TestClient(app)
    assert _login(client, mock_google, "viewer@example.com").status_code == 200
    body = client.get("/auth/oidc/session").json()
    assert body == {"email": "viewer@example.com", "role": "viewer"}

    assert client.post("/auth/oidc/logout").status_code == 200
    assert client.get("/auth/oidc/session").status_code == 401


def test_unauthorized_email_redirects_to_dashboard_error_page(mock_google, monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("OIDC_POST_LOGIN_URL", "http://localhost:3000/rounds")
    cb = _login(TestClient(app), mock_google, email="unauthorized@example.com")
    assert cb.status_code == 302
    assert cb.headers["location"] == "http://localhost:3000/login?error=unauthorized"
    assert "trustfl_oidc_session" not in cb.headers.get("set-cookie", "")


def test_unauthorized_email_keeps_403_json_without_post_login_url(mock_google, monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.delenv("OIDC_POST_LOGIN_URL", raising=False)
    cb = _login(TestClient(app), mock_google, email="unauthorized@example.com")
    assert cb.status_code == 403
    assert "not authorized" in cb.json()["detail"].lower()
