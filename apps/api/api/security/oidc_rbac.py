from __future__ import annotations

import hmac
import time
from dataclasses import dataclass
from enum import StrEnum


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
