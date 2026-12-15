import time

from apps.api.api.security.oidc_rbac import (
    OIDCPrincipal,
    RevocableSessionStore,
    Role,
    RotatingKeyRing,
    ServiceKey,
)


def test_oidc_principal_rbac_and_session_revocation():
    principal = OIDCPrincipal(
        subject="user-123",
        email="op@trustfl.local",
        role=Role.OPERATOR,
        federations=frozenset({"fed-a"}),
        session_id="sess-1",
    )
    assert principal.can_access_federation("fed-a") is True
    assert principal.can_access_federation("fed-b") is False

    sessions = RevocableSessionStore()
    assert sessions.is_revoked("sess-1") is False
    sessions.revoke("sess-1")
    assert sessions.is_revoked("sess-1") is True


def test_rotating_key_ring_supports_overlap_and_expiry():
    now = time.time()
    ring = RotatingKeyRing(
        [
            ServiceKey(key_id="k-old", secret="old-secret-key-12345", role=Role.OPERATOR, expires_at=now - 10),
            ServiceKey(key_id="k-new", secret="new-secret-key-12345", role=Role.OPERATOR, expires_at=now + 3600),
        ]
    )
    assert ring.authenticate("old-secret-key-12345", now=now) is None
    matched = ring.authenticate("new-secret-key-12345", now=now)
    assert matched is not None and matched.key_id == "k-new"
