import json
import logging
import os
import shlex
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import APIRouter, Response
from trustfl_observability import metrics

from apps.api.api.db.session import engine
from packages.env_safety import get_environment

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["Health"])


@router.get("/")
def health_check():
    return {"status": "ok"}


@router.get("/live")
def liveness():
    return {"status": "ok"}


@router.get("/ready")
def readiness(response: Response):
    checks = {
        "database": _database_ready(),
        "redis": _redis_ready(),
        "zkp": _zkp_ready(),
        "storage": _storage_ready(),
    }
    ready = all(checks.values())
    metrics.set("trustfl_readiness", 1 if ready else 0)
    _record_operational_gauges()
    response.status_code = 200 if ready else 503
    return {
        "status": "ready" if ready else "degraded",
        "checks": {
            name: "ready" if check_ready else "unavailable" for name, check_ready in checks.items()
        },
    }


def _record_operational_gauges() -> None:
    """Emit secret-expiry and backup-freshness gauges for Prometheus alerting."""
    now = time.time()
    raw_expiry = os.getenv("TLS_CERT_EXPIRY_EPOCH") or os.getenv("SECRET_EXPIRY_EPOCH")
    if raw_expiry:
        try:
            metrics.set("trustfl_secret_expiry_seconds", max(0.0, float(raw_expiry) - now))
        except ValueError:
            pass
    backup_dir = os.getenv("BACKUP_DIR")
    if backup_dir and Path(backup_dir).is_dir():
        verified: list[float] = []
        for marker in Path(backup_dir).glob("trustfl-*.dump.enc.verified"):
            archive = Path(str(marker).removesuffix(".verified"))
            manifest = Path(f"{archive}.sha256")
            try:
                recorded = marker.read_text(encoding="utf-8").strip().split()
                if len(recorded) != 2 or not archive.is_file() or not manifest.is_file():
                    continue
                expected = manifest.read_text(encoding="utf-8").strip().split()[0]
                if recorded[1] != expected:
                    continue
                verified.append(marker.stat().st_mtime)
            except (OSError, IndexError):
                continue
        if verified:
            metrics.set("trustfl_backup_age_seconds", max(0.0, now - max(verified)))


def _database_ready() -> bool:
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        return True
    except Exception as exc:
        logger.warning(
            "Readiness check failed dependency=database error_type=%s", type(exc).__name__
        )
        return False


def _redis_ready() -> bool:
    url = os.getenv("REDIS_URL")
    if not url:
        return get_environment() == "development"
    try:
        import redis

        return bool(
            redis.Redis.from_url(
                url,
                socket_connect_timeout=2,
                socket_timeout=2,
            ).ping()
        )
    except Exception as exc:
        logger.warning("Readiness check failed dependency=redis error_type=%s", type(exc).__name__)
        return False


def _zkp_ready() -> bool:
    if get_environment() != "production":
        return True
    artifacts_dir = os.getenv("ZKP_ARTIFACTS_DIR", "").strip()
    verify_cmd = os.getenv("ZKP_VERIFY_COMMAND", "").strip()
    if not artifacts_dir or not verify_cmd:
        return False
    try:
        artifacts = Path(artifacts_dir)
        key = json.loads((artifacts / "verification_key.json").read_text(encoding="utf-8"))
        command = shlex.split(verify_cmd)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(key, dict) or key.get("protocol") != "groth16" or key.get("curve") != "bn128":
        return False
    try:
        if key.get("nPublic") is not None and int(key["nPublic"]) != 5:
            return False
    except (TypeError, ValueError):
        return False
    if not command or shutil.which(command[0]) is None:
        return False
    if len(command) > 1 and ("/" in command[1] or command[1].endswith((".js", ".mjs", ".cjs"))):
        return Path(command[1]).is_file()
    return True


def _storage_ready() -> bool:
    if os.getenv("STORAGE_BACKEND", "local").lower() == "ipfs":
        api_url = (os.getenv("IPFS_API_URL") or os.getenv("IPFS_URL") or "").rstrip("/")
        if not api_url:
            return False
        try:
            request = urllib.request.Request(f"{api_url}/api/v0/id", data=b"", method="POST")
            with urllib.request.urlopen(request, timeout=3) as response:
                body = json.loads(response.read())
            return isinstance(body, dict) and bool(body.get("ID"))
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            ValueError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as exc:
            logger.warning(
                "Readiness check failed dependency=ipfs error_type=%s", type(exc).__name__
            )
            return False
    path = Path(os.getenv("STORAGE_LOCAL_DIR", "/tmp/trustfl-artifacts"))
    target = path if path.exists() else path.parent
    return target.is_dir() and os.access(target, os.W_OK)
