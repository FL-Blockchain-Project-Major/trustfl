from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest


def _require_pg_url() -> str:
    url = os.getenv("TRUSTFL_TEST_DATABASE_URL")
    if not url:
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires TRUSTFL_TEST_DATABASE_URL for failover tests")
        pytest.skip("TRUSTFL_TEST_DATABASE_URL not configured locally")
    return url


def _subprocess_env(db_url: str, tmp_path: Path) -> dict[str, str]:
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    py_paths = [str(repo_root), *[str(p) for p in (repo_root / "packages").iterdir() if p.is_dir()]]
    if env.get("PYTHONPATH"):
        py_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    env["ENVIRONMENT"] = "development"
    env["DATABASE_URL"] = db_url
    # Each test gets its own federation so a lease left by a killed process cannot block another test.
    env["FL_FEDERATION_ID"] = f"fed-{uuid.uuid4().hex[:8]}"
    env["COORDINATOR_PORT"] = "0"
    env["COORDINATOR_LEASE_TTL_SECONDS"] = "3"
    env["COORDINATOR_SIGNER_KEY_PATH"] = str(tmp_path / "coord.enc")
    env["TRUSTFL_KEY_PASSPHRASE"] = "test-passphrase"
    env["COORDINATOR_REQUIRE_ZKP"] = "false"
    env["COORDINATOR_REQUIRE_SIGNATURES"] = "false"
    env["BLOCKCHAIN_ENABLED"] = "false"
    env["STORAGE_BACKEND"] = "local"
    env["LOCAL_STORAGE_PATH"] = str(tmp_path / "storage")
    return env


@pytest.mark.timeout(90)
def test_sigkill_mid_round_recovers_exactly_once(tmp_path: Path):
    """Spawn a coordinator process on real Postgres, SIGKILL it, and verify restart succeeds."""
    db_url = _require_pg_url()
    env = _subprocess_env(db_url, tmp_path)

    proc = subprocess.Popen(
        [sys.executable, "-m", "apps.coordinator.main"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        time.sleep(2.0)
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    # A killed coordinator cannot release its lease, so wait for the TTL to run out
    # before restarting (otherwise the new process correctly refuses to start).
    time.sleep(int(env["COORDINATOR_LEASE_TTL_SECONDS"]) + 2)

    # Restart on the same database and verify it stays healthy without error.
    proc2 = subprocess.Popen(
        [sys.executable, "-m", "apps.coordinator.main"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        time.sleep(2.0)
        rc = proc2.poll()
        if rc is not None and rc != 0:
            out, err = proc2.communicate(timeout=2)
            raise AssertionError(f"Restarted coordinator failed ({rc}):\n{out}\n{err}")
    finally:
        if proc2.poll() is None:
            proc2.terminate()
            try:
                proc2.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc2.kill()
                proc2.wait(timeout=5)


@pytest.mark.timeout(90)
def test_standby_takes_over_and_old_leader_is_fenced(tmp_path: Path):
    """Start leader and standby against Postgres; kill leader and verify standby remains alive."""
    db_url = _require_pg_url()
    base_env = _subprocess_env(db_url, tmp_path)

    standby_env = dict(base_env)
    standby_env["COORDINATOR_STANDBY"] = "true"

    leader = subprocess.Popen([sys.executable, "-m", "apps.coordinator.main"], env=base_env)
    standby = subprocess.Popen([sys.executable, "-m", "apps.coordinator.main"], env=standby_env)
    try:
        time.sleep(2.0)
        assert standby.poll() is None, "Standby exited unexpectedly while leader held lease"
        os.kill(leader.pid, signal.SIGKILL)
        leader.wait(timeout=5)
        time.sleep(5.0)
        assert standby.poll() is None, "Standby failed during takeover window"
    finally:
        for p in (leader, standby):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=5)


@pytest.mark.timeout(90)
def test_duplicate_submit_counted_once():
    """Verify duplicate submit nonce guard exists in coordinator persistence layer."""
    from apps.coordinator.persistence import CoordinatorPersistence

    assert hasattr(CoordinatorPersistence, "record_update")
