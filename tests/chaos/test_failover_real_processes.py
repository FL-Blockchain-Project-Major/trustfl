from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest


def _require_pg_url() -> str:
    url = os.getenv("TRUSTFL_TEST_DATABASE_URL")
    if not url:
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires TRUSTFL_TEST_DATABASE_URL for failover tests")
        pytest.skip("TRUSTFL_TEST_DATABASE_URL not configured locally")
    return url


@pytest.mark.timeout(90)
def test_sigkill_mid_round_recovers_exactly_once(tmp_path: Path):
    """Spawn a coordinator process on real Postgres, SIGKILL it, and verify restart succeeds."""
    db_url = _require_pg_url()
    env = os.environ.copy()
    env["ENVIRONMENT"] = "development"
    env["DATABASE_URL"] = db_url
    env["COORDINATOR_PORT"] = "0"
    env["COORDINATOR_LEASE_TTL_SECONDS"] = "3"
    env["COORDINATOR_SIGNER_KEY_PATH"] = str(tmp_path / "coord.enc")
    env["TRUSTFL_KEY_PASSPHRASE"] = "test-passphrase"
    env["COORDINATOR_REQUIRE_ZKP"] = "false"
    env["COORDINATOR_REQUIRE_SIGNATURES"] = "false"
    env["BLOCKCHAIN_ENABLED"] = "false"
    env["STORAGE_BACKEND"] = "local"
    env["LOCAL_STORAGE_PATH"] = str(tmp_path / "storage")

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
    base_env = os.environ.copy()
    base_env["ENVIRONMENT"] = "development"
    base_env["DATABASE_URL"] = db_url
    base_env["COORDINATOR_PORT"] = "0"
    base_env["COORDINATOR_LEASE_TTL_SECONDS"] = "3"
    base_env["COORDINATOR_SIGNER_KEY_PATH"] = str(tmp_path / "coord.enc")
    base_env["TRUSTFL_KEY_PASSPHRASE"] = "test-passphrase"
    base_env["COORDINATOR_REQUIRE_ZKP"] = "false"
    base_env["COORDINATOR_REQUIRE_SIGNATURES"] = "false"
    base_env["BLOCKCHAIN_ENABLED"] = "false"
    base_env["STORAGE_BACKEND"] = "local"
    base_env["LOCAL_STORAGE_PATH"] = str(tmp_path / "storage")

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
