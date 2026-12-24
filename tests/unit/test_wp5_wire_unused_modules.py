from __future__ import annotations

import os

os.environ.setdefault("ENVIRONMENT", "development")

import pytest

from packages.crypto.trustfl_crypto import key_signer


def test_build_signer_refuses_raw_env_keys_in_production(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("COORDINATOR_PRIVATE_KEY_B64", "fake-raw-key")
    monkeypatch.delenv("TRUSTFL_ALLOW_RAW_ENV_KEYS", raising=False)
    with pytest.raises(RuntimeError, match="raw key material"):
        key_signer.build_signer_from_env(
            key_path=tmp_path / "coord.key.enc",
            passphrase="test-passphrase",
        )


def test_oidc_fail_closed_cases(monkeypatch):
    import time

    from fastapi import HTTPException

    from apps.api.api.security.oidc_rbac import (
        DEFAULT_GOOGLE_ISSUER,
        Role,
        verify_google_id_claims,
    )

    # PR-B moved the client ID out of source: it now comes from OIDC_CLIENT_ID.
    client_id = "test-client.apps.googleusercontent.com"
    monkeypatch.setenv("OIDC_CLIENT_ID", client_id)
    monkeypatch.setenv("OIDC_ADMIN_EMAILS", "admin@example.com")
    monkeypatch.setenv("OIDC_READ_EMAILS", "reader@example.com")
    now = time.time()
    base = {
        "iss": DEFAULT_GOOGLE_ISSUER,
        "aud": client_id,
        "exp": now + 300,
        "nonce": "n1",
        "email_verified": True,
        "email": "admin@example.com",
        "sub": "sub-123",
    }
    principal = verify_google_id_claims(base, expected_nonce="n1", now=now)
    assert principal.role == Role.ADMIN
    assert principal.subject == "sub-123"

    # Unknown email -> 403
    with pytest.raises(HTTPException) as exc:
        verify_google_id_claims({**base, "email": "stranger@example.com"}, "n1", now=now)
    assert exc.value.status_code == 403

    # Unverified email -> 403
    with pytest.raises(HTTPException) as exc:
        verify_google_id_claims({**base, "email_verified": False}, "n1", now=now)
    assert exc.value.status_code == 403

    # Wrong audience -> 401
    with pytest.raises(HTTPException) as exc:
        verify_google_id_claims({**base, "aud": "wrong-client-id"}, "n1", now=now)
    assert exc.value.status_code == 401

    # Expired token -> 401
    with pytest.raises(HTTPException) as exc:
        verify_google_id_claims({**base, "exp": now - 10}, "n1", now=now)
    assert exc.value.status_code == 401

    # No OIDC_CLIENT_ID configured -> every token is refused (fail closed).
    monkeypatch.delenv("OIDC_CLIENT_ID", raising=False)
    with pytest.raises(HTTPException) as exc:
        verify_google_id_claims(base, "n1", now=now)
    assert exc.value.status_code == 401
