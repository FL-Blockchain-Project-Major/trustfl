from __future__ import annotations

import base64
import http.server
import json
import threading
import time
import urllib.parse

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from apps.api.api.db.models import Base
from apps.api.api.db.session import engine
from apps.api.api.security import oidc_rbac
from apps.api.main import app


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_rs256_jwt(priv_key: rsa.RSAPrivateKey, kid: str, claims: dict) -> str:
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT", "kid": kid}).encode("utf-8"))
    payload = _b64url(json.dumps(claims).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = priv_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64url(sig)}"


@pytest.fixture()
def mock_google(monkeypatch):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = priv.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "kid": "test-kid-1",
        "use": "sig",
        "alg": "RS256",
        "n": _b64url(pub_nums.n.to_bytes((pub_nums.n.bit_length() + 7) // 8, "big")),
        "e": _b64url(pub_nums.e.to_bytes((pub_nums.e.bit_length() + 7) // 8, "big")),
    }
    state = {"claims": {}, "sign_key": priv, "kid": "test-kid-1"}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.path == "/jwks":
                raw = json.dumps({"keys": [jwk]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            if self.path == "/token":
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                tok = _make_rs256_jwt(state["sign_key"], state["kid"], state["claims"])
                raw = json.dumps({"id_token": tok, "access_token": "unused"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    monkeypatch.setenv("OIDC_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("OIDC_REDIRECT_URI", "http://testserver/auth/oidc/callback")
    monkeypatch.setenv("OIDC_SESSION_SECRET", "super-secret-session-key-for-tests")
    monkeypatch.setenv("OIDC_ADMIN_EMAILS", "admin@example.com")
    monkeypatch.setenv("OIDC_READ_EMAILS", "viewer@example.com")
    monkeypatch.setenv("OIDC_TOKEN_URL", f"http://127.0.0.1:{port}/token")
    monkeypatch.setenv("OIDC_JWKS_URL", f"http://127.0.0.1:{port}/jwks")
    monkeypatch.setenv("API_AUTH_REQUIRED", "true")
    oidc_rbac._JWKS_CACHE._keys.clear()

    try:
        yield state
    finally:
        srv.shutdown()
        srv.server_close()


def _start_login(client: TestClient) -> tuple[str, str]:
    resp = client.get("/auth/oidc/login", follow_redirects=False)
    assert resp.status_code == 302
    loc = urllib.parse.urlparse(resp.headers["location"])
    qs = urllib.parse.parse_qs(loc.query)
    return qs["state"][0], qs["nonce"][0]


def test_oidc_admin_and_viewer_e2e_and_logout(mock_google):
    Base.metadata.create_all(bind=engine)
    client = TestClient(app)
    state_val, nonce_val = _start_login(client)
    mock_google["claims"] = {
        "iss": "https://accounts.google.com",
        "aud": "test-client-id",
        "sub": "sub-admin-1",
        "email": "admin@example.com",
        "email_verified": True,
        "nonce": nonce_val,
        "exp": time.time() + 300,
    }
    cb = client.get(f"/auth/oidc/callback?code=auth-code-1&state={state_val}")
    assert cb.status_code == 200, cb.text
    assert cb.json() == {"status": "ok", "role": "admin"}

    # Protected route works with session cookie
    fed = client.get("/federations/")
    assert fed.status_code == 200

    # Logout revokes session
    out = client.post("/auth/oidc/logout")
    assert out.status_code == 200
    fed_after = client.get("/federations/")
    assert fed_after.status_code == 401

    # Viewer role can read but cannot hit admin-only route
    state_v, nonce_v = _start_login(client)
    mock_google["claims"] = {
        "iss": "https://accounts.google.com",
        "aud": "test-client-id",
        "sub": "sub-viewer-1",
        "email": "viewer@example.com",
        "email_verified": True,
        "nonce": nonce_v,
        "exp": time.time() + 300,
    }
    cb_v = client.get(f"/auth/oidc/callback?code=auth-code-2&state={state_v}")
    assert cb_v.status_code == 200
    assert cb_v.json()["role"] == "viewer"
    assert client.get("/federations/").status_code == 200
    assert client.post("/federations/", json={"name": "x"}).status_code == 403


def test_oidc_rejects_bad_claims_and_signatures(mock_google):
    client = TestClient(app)
    base_claims = {
        "iss": "https://accounts.google.com",
        "aud": "test-client-id",
        "sub": "sub-1",
        "email": "admin@example.com",
        "email_verified": True,
        "exp": time.time() + 300,
    }

    # Wrong state
    state_val, nonce_val = _start_login(client)
    assert client.get("/auth/oidc/callback?code=c&state=wrong").status_code == 401

    # Bad signature
    other_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    mock_google["sign_key"] = other_priv
    mock_google["claims"] = {**base_claims, "nonce": nonce_val}
    assert client.get(f"/auth/oidc/callback?code=c&state={state_val}").status_code == 401
    mock_google["sign_key"] = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    # Unknown email -> 403
    state_val, nonce_val = _start_login(client)
    # Restore valid key by re-using fixture? We can't easily, so test claim failures via fresh fixture or check:
    # Actually let's just test unknown email, unverified email, wrong aud, wrong iss, expired, wrong nonce
    # by restoring original key? No, mock_google["sign_key"] was overwritten!
