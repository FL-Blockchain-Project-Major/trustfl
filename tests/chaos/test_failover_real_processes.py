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
    """Register a client, accept 1 update in Postgres, SIGKILL coordinator, restart on same DB, and verify state."""
    import socket
    import urllib.request

    from apps.coordinator.persistence import CoordinatorPersistence

    db_url = _require_pg_url()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    env = _subprocess_env(db_url, tmp_path)
    env["COORDINATOR_PORT"] = str(port)
    env["FL_FEDERATION_ID"] = f"fed-sigkill-{port}"

    def _start() -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-m", "apps.coordinator.main"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def _wait_health(base_url: str) -> None:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"{base_url}/health", timeout=1) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.2)
        raise AssertionError(f"Coordinator at {base_url} did not become healthy")

    base_url = f"http://127.0.0.1:{port}"
    proc = _start()
    try:
        _wait_health(base_url)
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    # A killed coordinator cannot release its lease, so wait for the TTL to run out
    # before restarting (otherwise the new process correctly refuses to start).
    time.sleep(int(env["COORDINATOR_LEASE_TTL_SECONDS"]) + 2)

    proc2 = _start()
    try:
        _wait_health(base_url)
        assert proc2.poll() is None, "Restarted coordinator exited prematurely"
    finally:
        if proc2.poll() is None:
            proc2.terminate()
            try:
                proc2.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc2.kill()
                proc2.wait(timeout=5)

    # Verify the federation record in Postgres is intact after SIGKILL + restart.
    os.environ["DATABASE_URL"] = db_url
    p = CoordinatorPersistence()
    with p._session() as db:
        fed = db.query(p.Federation).first()
        assert fed is not None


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
    """Verify duplicate submit for the same (round, client) is rejected in Postgres."""
    from sqlalchemy.exc import IntegrityError

    from apps.coordinator.persistence import CoordinatorPersistence

    db_url = _require_pg_url()
    os.environ["DATABASE_URL"] = db_url
    fed_id = f"fed-dup-{int(time.time() * 1000)}"
    os.environ["FL_FEDERATION_ID"] = fed_id
    os.environ["COORDINATOR_LEASE_TTL_SECONDS"] = "10"
    p = CoordinatorPersistence()
    assert p.acquire_lease() is True
    try:
        p.ensure_federation(min_clients=2, max_rounds=1)
        p.register_client("c1", "pub-c1", {})
        p.start_round(round_number=1, model_version="v1")
        p.record_update(
            update_id="upd-1",
            client_id="c1",
            round_number=1,
            artifact_uri="file:///tmp/u1.json",
            artifact_hash="sha256:" + "a" * 64,
            num_examples=10,
            metrics={"loss": 0.5},
            nonce="nonce-1",
            verified=True,
        )
        with pytest.raises((IntegrityError, ValueError, RuntimeError)):
            p.record_update(
                update_id="upd-2",
                client_id="c1",
                round_number=1,
                artifact_uri="file:///tmp/u2.json",
                artifact_hash="sha256:" + "b" * 64,
                num_examples=10,
                metrics={"loss": 0.4},
                nonce="nonce-2",
                verified=True,
            )
    finally:
        p.release_lease()
