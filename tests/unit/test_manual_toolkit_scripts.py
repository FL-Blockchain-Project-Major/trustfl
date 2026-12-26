"""The scripts the manual setup relies on must at least parse, and the secret generator must
produce private, distinct keys without clobbering an existing file."""

from __future__ import annotations

import base64
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
SECRET_KEYS = (
    "API_READ_KEY",
    "API_WRITE_KEY",
    "API_ADMIN_KEY",
    "DASHBOARD_ACCESS_KEY",
    "OIDC_SESSION_SECRET",
    "TRUSTFL_KEY_PASSPHRASE",
    "TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64",
)


def _need(tool: str) -> None:
    if shutil.which(tool) is None:
        if os.getenv("CI") == "true":
            pytest.fail(f"CI=true requires {tool} to be installed")
        pytest.skip(f"{tool} is not installed")


@pytest.mark.parametrize("script", sorted(p.name for p in SCRIPTS.glob("*.sh")))
def test_shell_scripts_have_valid_syntax(script):
    _need("bash")
    result = subprocess.run(
        ["bash", "-n", str(SCRIPTS / script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("script", sorted(p.name for p in SCRIPTS.glob("*.py")))
def test_python_scripts_compile(script):
    path = SCRIPTS / script
    compile(path.read_text(encoding="utf-8"), str(path), "exec")


@pytest.mark.parametrize("doc", ["MANUAL_TESTING.md", "MANUAL_STEPS.md"])
def test_manual_runbooks_reference_only_existing_scripts(doc):
    text = (REPO / "docs" / "runbooks" / doc).read_text(encoding="utf-8")
    missing = sorted(
        {m for m in re.findall(r"scripts/[A-Za-z0-9_.\-]+", text) if not (REPO / m).exists()}
    )
    assert not missing, f"{doc} references scripts that do not exist: {missing}"


def _run_gen(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["HOME"] = str(home)
    return subprocess.run(
        ["bash", str(SCRIPTS / "gen_local_secrets.sh"), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _read_env(path: Path) -> dict[str, str]:
    return dict(
        line.split("=", 1)
        for line in path.read_text().splitlines()
        if line and not line.startswith("#")
    )


def test_gen_local_secrets_writes_private_distinct_keys(tmp_path):
    _need("openssl")
    result = _run_gen(tmp_path)
    assert result.returncode == 0, result.stderr

    secrets_dir = tmp_path / "trustfl-secrets"
    env_file = secrets_dir / "trustfl.env"
    backup_key = secrets_dir / "backup.key"
    assert stat.S_IMODE(secrets_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(backup_key.stat().st_mode) == 0o600

    values = _read_env(env_file)
    for key in SECRET_KEYS:
        assert values.get(key), f"{key} missing or empty"
    assert len({values[k] for k in SECRET_KEYS}) == len(SECRET_KEYS), "secrets must all differ"
    assert len(base64.b64decode(values["TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64"])) == 32
    assert len(base64.b64decode(backup_key.read_text().strip())) == 32
    assert values["BACKUP_ENCRYPTION_KEY_FILE"] == str(backup_key)
    # Never echo secret values to the terminal.
    assert not any(values[k] in result.stdout + result.stderr for k in SECRET_KEYS)


def test_gen_local_secrets_refuses_to_overwrite_without_force(tmp_path):
    _need("openssl")
    assert _run_gen(tmp_path).returncode == 0
    env_file = tmp_path / "trustfl-secrets" / "trustfl.env"
    before = env_file.read_text()

    refused = _run_gen(tmp_path)
    assert refused.returncode != 0
    assert "Refusing to overwrite" in refused.stderr
    assert env_file.read_text() == before

    forced = _run_gen(tmp_path, "--force")
    assert forced.returncode == 0, forced.stderr
    assert env_file.read_text() != before
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def _run_preflight(env_file: Path, **extra: str) -> subprocess.CompletedProcess:
    _need("bash")
    env = os.environ.copy()
    env["TRUSTFL_ENV_FILE"] = str(env_file)
    env.update(extra)
    return subprocess.run(
        ["bash", str(SCRIPTS / "preflight.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_preflight_flags_a_missing_secrets_file(tmp_path):
    result = _run_preflight(tmp_path / "nope.env")
    assert result.returncode != 0
    assert "not found" in result.stderr
    assert "gen_local_secrets.sh" in result.stderr


def test_preflight_flags_a_world_readable_secrets_file(tmp_path):
    env_file = tmp_path / "trustfl.env"
    env_file.write_text("API_READ_KEY=abc\n")
    env_file.chmod(0o644)
    result = _run_preflight(env_file)
    assert result.returncode != 0
    assert "mode 644" in result.stderr


def test_preflight_rejects_dev_keys_in_production(tmp_path):
    env_file = tmp_path / "trustfl.env"
    env_file.write_text("API_READ_KEY=ci-read-key\n")
    env_file.chmod(0o600)
    result = _run_preflight(env_file, ENVIRONMENT="production")
    assert result.returncode != 0
    assert "test/dev keys" in result.stderr
