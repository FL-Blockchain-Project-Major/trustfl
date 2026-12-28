from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from enum import StrEnum

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from packages.env_safety import get_environment

DEFAULT_GOOGLE_ISSUER = "https://accounts.google.com"
DEFAULT_GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
DEFAULT_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
DEFAULT_GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"

OIDC_TX_COOKIE = "trustfl_oidc_tx"
OIDC_SESSION_COOKIE = "trustfl_oidc_session"


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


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
    """Tracks revoked operator session IDs (Redis-backed when REDIS_URL is set)."""

    def __init__(self) -> None:
        self._revoked: set[str] = set()

    def _redis(self):
        url = os.getenv("REDIS_URL", "").strip()
        if not url:
            return None
        try:
            import redis

            return redis.Redis.from_url(url, decode_responses=True)
        except Exception:
            return None

    def revoke(self, session_id: str, ttl_seconds: int = 86400) -> None:
        self._revoked.add(session_id)
        client = self._redis()
        if client is not None:
            try:
                client.setex(f"trustfl:revoked_session:{session_id}", ttl_seconds, "1")
            except Exception:
                pass

    def is_revoked(self, session_id: str) -> bool:
        if session_id in self._revoked:
            return True
        client = self._redis()
        if client is not None:
            try:
                return bool(client.exists(f"trustfl:revoked_session:{session_id}"))
            except Exception:
                pass
        return False


_SESSION_STORE = RevocableSessionStore()


def get_session_store() -> RevocableSessionStore:
    return _SESSION_STORE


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


class JWKSCache:
    """Fetches and caches Google JWKS with TTL and key-rotation refresh."""

    def __init__(self, ttl_seconds: int = 300) -> None:
        self.ttl_seconds = ttl_seconds
        self._keys: dict[str, rsa.RSAPublicKey] = {}
        self._fetched_at: float = 0.0

    def _fetch(self, jwks_url: str) -> dict[str, rsa.RSAPublicKey]:
        req = urllib.request.Request(jwks_url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Failed to fetch OIDC JWKS") from exc
        parsed: dict[str, rsa.RSAPublicKey] = {}
        for jwk in data.get("keys", []):
            if jwk.get("kty") != "RSA" or not jwk.get("kid") or not jwk.get("n") or not jwk.get("e"):
                continue
            n = int.from_bytes(_b64url_decode(jwk["n"]), "big")
            e = int.from_bytes(_b64url_decode(jwk["e"]), "big")
            parsed[jwk["kid"]] = rsa.RSAPublicNumbers(e, n).public_key()
        self._keys = parsed
        self._fetched_at = time.time()
        return parsed

    def get_key(self, kid: str, jwks_url: str) -> rsa.RSAPublicKey:
        now = time.time()
        if not self._keys or (now - self._fetched_at) > self.ttl_seconds or kid not in self._keys:
            self._fetch(jwks_url)
        key = self._keys.get(kid)
        if key is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown OIDC signing key")
        return key


_JWKS_CACHE = JWKSCache()


def _verify_rs256_id_token(id_token: str, jwks_url: str) -> dict:
    parts = id_token.split(".")
    if len(parts) != 3:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Malformed OIDC ID token")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC ID token encoding") from exc
    if header.get("alg") != "RS256" or not header.get("kid"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unsupported OIDC ID token algorithm")
    pub_key = _JWKS_CACHE.get_key(str(header["kid"]), jwks_url)
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    try:
        pub_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC ID token signature") from exc
    return claims


def _session_secret() -> bytes:
    secret = os.getenv("OIDC_SESSION_SECRET", "")
    if not secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "OIDC_SESSION_SECRET not configured")
    return secret.encode("utf-8")


def _sign_cookie_payload(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = _b64url_encode(raw)
    sig = _b64url_encode(hmac.new(_session_secret(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def _verify_cookie_payload(token: str) -> dict:
    if "." not in token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC session cookie")
    body, sig = token.rsplit(".", 1)
    expected = _b64url_encode(hmac.new(_session_secret(), body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig.encode("ascii"), expected.encode("ascii")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC session signature")
    try:
        data = json.loads(_b64url_decode(body).decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Malformed OIDC session") from exc
    if float(data.get("exp") or 0) <= time.time():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Expired OIDC session")
    return data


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
    client_id = os.getenv("OIDC_CLIENT_ID", "")
    issuer = os.getenv("OIDC_ISSUER", DEFAULT_GOOGLE_ISSUER)
    ts = time.time() if now is None else now
    iss = str(claims.get("iss") or "")
    if iss not in {issuer, "accounts.google.com"}:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC issuer")
    if not client_id or claims.get("aud") != client_id:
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
        session_id=f"oidc:{sub}:{secrets.token_hex(8)}",
    )


def authenticate_oidc_session_cookie(request: Request) -> OIDCPrincipal | None:
    raw = request.cookies.get(OIDC_SESSION_COOKIE)
    if not raw:
        return None
    data = _verify_cookie_payload(raw)
    sid = str(data.get("session_id") or "")
    if not sid or _SESSION_STORE.is_revoked(sid):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Revoked OIDC session")
    return OIDCPrincipal(
        subject=str(data["sub"]),
        email=str(data.get("email", "")),
        role=Role(str(data["role"])),
        federations=frozenset({"*"}),
        session_id=sid,
    )


def _post_login_url() -> str | None:
    """Fixed, operator-configured landing page after a successful login.

    It is read from the environment only (never from the request), so it cannot be
    used as an open redirect.  Anything that is not an absolute http(s) URL is ignored
    and the callback keeps returning its JSON body.
    """
    raw = os.getenv("OIDC_POST_LOGIN_URL", "").strip()
    if not raw:
        return None
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return raw


def _dashboard_login_error_url(landing: str, error_code: str) -> str:
    """Build a same-origin /login?error=... URL from the configured post-login URL."""
    parsed = urllib.parse.urlparse(landing)
    base = f"{parsed.scheme}://{parsed.netloc}/login"
    return f"{base}?{urllib.parse.urlencode({'error': error_code})}"


oidc_router = APIRouter(prefix="/auth/oidc", tags=["Auth"])


@oidc_router.get("/login")
def oidc_login():
    client_id = os.getenv("OIDC_CLIENT_ID", "")
    redirect_uri = os.getenv("OIDC_REDIRECT_URI", "")
    if not client_id or not redirect_uri:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "OIDC_CLIENT_ID or OIDC_REDIRECT_URI not configured")
    _session_secret()

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(48)
    code_challenge = _b64url_encode(hashlib.sha256(code_verifier.encode("ascii")).digest())

    tx_cookie = _sign_cookie_payload(
        {"state": state, "nonce": nonce, "code_verifier": code_verifier, "exp": time.time() + 600}
    )
    auth_url = os.getenv("OIDC_AUTH_URL", DEFAULT_GOOGLE_AUTH_URL)
    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    resp = RedirectResponse(url=f"{auth_url}?{params}", status_code=status.HTTP_302_FOUND)
    resp.set_cookie(
        OIDC_TX_COOKIE,
        tx_cookie,
        httponly=True,
        samesite="lax",
        secure=get_environment() != "development",
        max_age=600,
    )
    return resp


@oidc_router.get("/callback")
def oidc_callback(request: Request, response: Response, code: str | None = None, state: str | None = None):
    """Google OIDC authorization code + PKCE + JWKS callback endpoint."""
    client_id = os.getenv("OIDC_CLIENT_ID", "")
    client_secret = os.getenv("OIDC_CLIENT_SECRET", "")
    redirect_uri = os.getenv("OIDC_REDIRECT_URI", "")
    if not client_id or not client_secret or not redirect_uri:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "OIDC client credentials not configured")
    if not code or not state:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Missing authorization code or state")

    tx_raw = request.cookies.get(OIDC_TX_COOKIE)
    if not tx_raw:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Missing OIDC transaction cookie")
    tx = _verify_cookie_payload(tx_raw)
    if not hmac.compare_digest(state.encode("utf-8"), str(tx.get("state", "")).encode("utf-8")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid OIDC state")

    token_url = os.getenv("OIDC_TOKEN_URL", DEFAULT_GOOGLE_TOKEN_URL)
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
            "code_verifier": str(tx.get("code_verifier", "")),
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        token_url,
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            token_data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "OIDC code exchange failed") from exc

    id_token = token_data.get("id_token")
    if not id_token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing id_token in OIDC response")

    landing = _post_login_url()
    jwks_url = os.getenv("OIDC_JWKS_URL", DEFAULT_GOOGLE_JWKS_URL)
    claims = _verify_rs256_id_token(str(id_token), jwks_url)
    try:
        principal = verify_google_id_claims(claims, expected_nonce=str(tx.get("nonce", "")))
    except HTTPException as exc:
        if landing and exc.status_code == status.HTTP_403_FORBIDDEN:
            detail_lower = str(exc.detail).lower()
            error_code = "email_unverified" if "not verified" in detail_lower else "unauthorized"
            err_resp = RedirectResponse(
                url=_dashboard_login_error_url(landing, error_code),
                status_code=status.HTTP_302_FOUND,
            )
            err_resp.delete_cookie(OIDC_TX_COOKIE)
            return err_resp
        raise

    session_cookie = _sign_cookie_payload(
        {
            "sub": principal.subject,
            "email": principal.email,
            "role": principal.role.value,
            "session_id": principal.session_id,
            "exp": time.time() + 3600,
        }
    )
    is_prod = get_environment() != "development"
    target: Response = (
        RedirectResponse(url=landing, status_code=status.HTTP_302_FOUND) if landing else response
    )
    target.delete_cookie(OIDC_TX_COOKIE)
    target.set_cookie(
        OIDC_SESSION_COOKIE,
        session_cookie,
        httponly=True,
        samesite="lax",
        secure=is_prod,
        max_age=3600,
    )
    if landing:
        return target
    return {"status": "ok", "role": principal.role.value}


@oidc_router.get("/session")
def oidc_session(request: Request):
    """Report the signed-in OIDC user.  The dashboard calls this server-to-server to
    validate the session cookie it receives, so revocation and role mapping stay in
    one place (this API)."""
    principal = authenticate_oidc_session_cookie(request)
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "No OIDC session")
    return {"email": principal.email, "role": principal.role.value}


@oidc_router.post("/logout")
def oidc_logout(request: Request, response: Response):
    principal = authenticate_oidc_session_cookie(request)
    if principal is not None:
        _SESSION_STORE.revoke(principal.session_id)
    response.delete_cookie(OIDC_SESSION_COOKIE)
    return {"status": "logged_out"}
