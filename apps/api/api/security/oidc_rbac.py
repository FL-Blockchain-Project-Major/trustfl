from __future__ import annotations

import hmac
import os
import time
from dataclasses import dataclass
from enum import StrEnum

from fastapi import APIRouter, HTTPException, status

GOOGLE_OIDC_ISSUER = "https://accounts.google.com"
GOOGLE_OIDC_CLIENT_ID = "1073633978006-t40c7j2gnck57ifv9lnvjl5hhn81obap.apps.googleusercontent.com"


class Role(StrEnum):
    VIEWER = "viewer"
    OPERATOR = "operator"
    ADMIN = "admin"


@dataclass(frozen=True)
class OIDCPrincipal:
    subject: str
    email: str
    role: Role
    federations: frozenset[str]
    session_id: str

    def can_access_federation(self, federation_id: str) -> bool:
        return "*" in self.federations or federation_id in self.federations


class RevocableSessionStore:
    """Tracks revoked operator session IDs."""

    def __init__(self) -> None:
        self._revoked: set[str] = set()

    def revoke(self, session_id: str) -> None:
        self._revoked.add(session_id)

    def is_revoked(self, session_id: str) -> bool:
        return session_id in self._revoked


@dataclass(frozen=True)
class ServiceKey:
    key_id: str
    secret: str
    role: Role
    expires_at: float


class RotatingKeyRing:
    """Overlapping service-to-service API key ring supporting zero-downtime rotation."""

    def __init__(self, keys: list[ServiceKey]) -> None:
        self._keys = list(keys)

    def authenticate(self, token: str, now: float | None = None) -> ServiceKey | None:
        ts = time.time() if now is None else now
        token_bytes = token.encode("utf-8")
        for key in self._keys:
            if key.expires_at > ts and hmac.compare_digest(token_bytes, key.secret.encode("utf-8")):
                return key
        return None


def _parse_email_set(env_var: str) -> set[str]:
    raw = os.getenv(env_var, "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def resolve_oidc_role_from_env(email: str) -> Role | None:
    """Resolve Role from OIDC_ADMIN_EMAILS / OIDC_READ_EMAILS; fail closed (None) for unknown."""
    normalized = email.strip().lower()
    if normalized in _parse_email_set("OIDC_ADMIN_EMAILS"):
        return Role.ADMIN
    if normalized in _parse_email_set("OIDC_READ_EMAILS"):
        return Role.VIEWER
    return None


def verify_google_id_claims(
    claims: dict,
    expected_nonce: str,
    now: float | None = None,
) -> OIDCPrincipal:
    """Validate Google OIDC ID token claims and map verified email to Role (fail closed)."""
    ts = time.time() if now is None else now
    iss = str(claims.get("iss") or "")
    if iss not in {GOOGLE_OIDC_ISSUER, "accounts.google.com"}:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC issuer")
    if claims.get("aud") != GOOGLE_OIDC_CLIENT_ID:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC audience")
    exp = float(claims.get("exp") or 0)
    if exp <= ts:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Expired OIDC token")
    if not expected_nonce or claims.get("nonce") != expected_nonce:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC nonce")
    if claims.get("email_verified") is not True:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "OIDC email is not verified")

    email = str(claims.get("email") or "").strip().lower()
    sub = str(claims.get("sub") or "").strip()
    if not email or not sub:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing email or sub in OIDC token")

    role = resolve_oidc_role_from_env(email)
    if role is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Email is not authorized for TrustFL")

    return OIDCPrincipal(
        subject=sub,
        email=email,
        role=role,
        federations=frozenset({"*"}),
        session_id=f"oidc:{sub}",
    )


oidc_router = APIRouter(prefix="/auth/oidc", tags=["Auth"])


@oidc_router.get("/callback")
def oidc_callback(code: str | None = None, state: str | None = None):
    """Google OIDC authorization code callback endpoint."""
    if not os.getenv("OIDC_CLIENT_SECRET"):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "OIDC_CLIENT_SECRET not configured")
    if not code:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Missing authorization code")
    return {"status": "ok", "code_received": True, "state": state}
