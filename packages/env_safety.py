"""Shared, fail-closed environment selection for TrustFL applications."""

from __future__ import annotations

import os

_KNOWN_ENVIRONMENTS = frozenset({"development", "production", "staging", "prod"})


def get_environment() -> str:
    """Return the configured environment, defaulting safely to production.

    Rejecting misspellings prevents a deployment from accidentally selecting a
    less restrictive code path due to an unrecognised value.
    """
    environment = os.getenv("ENVIRONMENT", "").strip().lower() or "production"
    if environment not in _KNOWN_ENVIRONMENTS:
        choices = ", ".join(sorted(_KNOWN_ENVIRONMENTS))
        raise RuntimeError(f"Unknown ENVIRONMENT {environment!r}; expected one of: {choices}")
    return environment


def is_production_like() -> bool:
    return get_environment() in ("production", "prod", "staging")


def validate_production_safety() -> None:
    """Fail closed if unsafe switches or dev defaults are active in production/staging."""
    if not is_production_like():
        return

    if os.getenv("COORDINATOR_REQUIRE_SIGNATURES", "true").strip().lower() == "false":
        raise RuntimeError("COORDINATOR_REQUIRE_SIGNATURES=false is forbidden in production")
    if os.getenv("COORDINATOR_INSECURE_DEV_AUTH", "").strip().lower() in ("1", "true", "yes"):
        raise RuntimeError("COORDINATOR_INSECURE_DEV_AUTH is forbidden in production")
    if os.getenv("API_AUTH_REQUIRED", "true").strip().lower() == "false":
        raise RuntimeError("API_AUTH_REQUIRED=false is forbidden in production")

    artifact_dir = os.getenv("TRUSTFL_ARTIFACT_DIR", "").strip()
    if artifact_dir.startswith("/tmp/"):
        raise RuntimeError(f"Ephemeral artifact path '{artifact_dir}' is forbidden in production")

    for key_var in ("API_READ_KEY", "API_WRITE_KEY", "API_ADMIN_KEY", "DASHBOARD_ACCESS_KEY"):
        val = os.getenv(key_var, "").strip()
        if not val:
            continue
        if val.startswith("trustfl-") and val.endswith("-dev"):
            raise RuntimeError(f"Development key in {key_var} is forbidden in production")
        if len(val) < 16:
            raise RuntimeError(f"{key_var} must be at least 16 characters in production")

    read_k = os.getenv("API_READ_KEY", "").strip()
    admin_k = os.getenv("API_ADMIN_KEY", "").strip()
    if read_k and admin_k and read_k == admin_k:
        raise RuntimeError("API_READ_KEY and API_ADMIN_KEY must not be identical in production")
