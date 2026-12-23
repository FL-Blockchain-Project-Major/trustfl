import hmac
import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.responses import Response
from trustfl_observability import metrics

from apps.api.api.db.session import create_all_tables
from apps.api.api.middleware.security import (
    AuditLogMiddleware,
    GlobalRateLimitMiddleware,
    RequestSizeLimitMiddleware,
)
from apps.api.api.routers import (
    artifacts,
    blockchain,
    clients,
    federations,
    health,
    proofs,
    rounds,
    updates,
)
from packages.env_safety import get_environment, is_production_like, validate_production_safety

logger = logging.getLogger(__name__)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
                "severity": record.levelname,
                "service": "api",
                "environment": get_environment(),
                "logger": record.name,
                "message": record.getMessage(),
            },
            separators=(",", ":"),
        )


handler = logging.StreamHandler()
handler.setFormatter(
    _JsonFormatter()
    if get_environment() == "production"
    else logging.Formatter("%(asctime)s %(levelname)s %(name)s | %(message)s")
)
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), handlers=[handler], force=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_production_safety()
    from apps.api.api.db.session import check_config

    check_config(app)
    if get_environment() == "development":
        create_all_tables()
    yield


_IS_PROD = is_production_like()

app = FastAPI(
    title="TrustFL Control Plane API",
    description="API for managing TrustFL federations, rounds, clients, and verification metadata.",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None if _IS_PROD else "/docs",
    redoc_url=None if _IS_PROD else "/redoc",
    openapi_url=None if _IS_PROD else "/openapi.json",
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    response.headers.setdefault(
        "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
    )
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    return response


@app.middleware("http")
async def require_production_api_key(request: Request, call_next):
    """Require a role-scoped API key for non-public production endpoints."""
    is_public = (
        request.url.path
        in {"/health/", "/health/live", "/health/ready", "/metrics", "/auth/oidc/login", "/auth/oidc/callback"}
        or request.method == "OPTIONS"
    )
    configured = os.getenv("API_AUTH_REQUIRED")
    auth_required = (
        configured.lower() == "true"
        if configured is not None
        else get_environment() != "development"
    )
    if auth_required and not is_public:
        from apps.api.api.security.auth import AuthContext
        from apps.api.api.security.oidc_rbac import Role, authenticate_oidc_session_cookie

        try:
            oidc_principal = authenticate_oidc_session_cookie(request)
        except HTTPException:
            oidc_principal = None
        if oidc_principal is not None:
            role_map = {
                Role.ADMIN: "admin",
                Role.OPERATOR: "write",
                Role.VIEWER: "read",
            }
            request.state.auth = AuthContext(
                role=role_map[oidc_principal.role],
                federations=oidc_principal.federations,
                identity=oidc_principal.subject,
            )
            return await call_next(request)
        authorization = request.headers.get("Authorization", "")
        supplied = authorization.removeprefix("Bearer ").strip()
        role = (
            "admin"
            if request.method == "DELETE"
            or request.url.path.startswith("/clients/")
            and request.method in {"PUT", "PATCH"}
            else ("read" if request.method in {"GET", "HEAD"} else "write")
        )
        keys = {
            "read": os.getenv("API_READ_KEY", ""),
            "write": os.getenv("API_WRITE_KEY", ""),
            "admin": os.getenv("API_ADMIN_KEY", ""),
        }
        valid = any(
            expected
            and hmac.compare_digest(supplied, expected)
            and (key_role == role or key_role == "admin")
            for key_role, expected in keys.items()
        )
        legacy_allowed = (
            get_environment() != "production"
            and os.getenv("API_LEGACY_AUTH_COMPAT", "false").lower() == "true"
        )
        if not valid and legacy_allowed:
            legacy = os.getenv("API_SECRET_KEY", "")
            valid = bool(legacy and hmac.compare_digest(supplied, legacy))
        if not valid:
            logger.warning(
                "security_event=authentication_failure method=%s path=%s",
                request.method,
                request.url.path,
            )
            return JSONResponse(
                status_code=401,
                content={"success": False, "message": "Authentication required.", "data": None},
            )
    if auth_required and not is_public:
        from apps.api.api.security.auth import authenticate

        request.state.auth = authenticate(request)
    return await call_next(request)


@app.get("/metrics", include_in_schema=False)
def metrics_endpoint() -> Response:
    return Response(metrics.render(), media_type="text/plain; version=0.0.4")


def configured_cors_origins() -> list[str]:
    """Return the explicitly configured browser origins."""
    configured = os.getenv("CORS_ALLOWED_ORIGINS", "")
    origins = [origin.strip() for origin in configured.split(",") if origin.strip()]
    if get_environment() == "production":
        if not origins:
            raise RuntimeError("CORS_ALLOWED_ORIGINS must be configured in production")
        if "*" in origins:
            raise RuntimeError("Wildcard CORS origins are not allowed in production")
        return origins
    return origins or ["http://localhost:3000", "http://127.0.0.1:3000"]


app.add_middleware(
    CORSMiddleware,
    allow_origins=configured_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["*"],
)
app.add_middleware(RequestSizeLimitMiddleware)
app.add_middleware(AuditLogMiddleware)
app.add_middleware(GlobalRateLimitMiddleware)

# Include routers
from apps.api.api.security.oidc_rbac import oidc_router  # noqa: E402

app.include_router(oidc_router)
app.include_router(health.router)
app.include_router(federations.router)
app.include_router(clients.router)
app.include_router(rounds.router)
app.include_router(updates.router)
app.include_router(artifacts.router)
app.include_router(proofs.router)
app.include_router(blockchain.router)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, _exc: Exception):
    logger.exception("Unhandled exception while processing %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"success": False, "message": "An internal server error occurred.", "data": None},
    )
