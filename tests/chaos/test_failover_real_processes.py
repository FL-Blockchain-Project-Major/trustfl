from __future__ import annotations

import base64
import json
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


def _persistence_on(db_url: str, fed_id: str, monkeypatch: pytest.MonkeyPatch):
    """Return a CoordinatorPersistence that talks to *db_url*, whatever else has been imported.

    ``apps.api.api.db.session`` reads DATABASE_URL once, at first import, and falls back to a
    SQLite file. In the full suite other test modules import it during collection, so its
    module-level ``SessionLocal`` can point at a different database than the coordinator
    subprocesses use. Bind the session factory explicitly instead of trusting the environment.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from apps.coordinator.persistence import CoordinatorPersistence

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("FL_FEDERATION_ID", fed_id)
    persistence = CoordinatorPersistence()
    persistence.SessionLocal = sessionmaker(
        autocommit=False, autoflush=False, bind=create_engine(db_url)
    )
    return persistence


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
def test_sigkill_mid_round_recovers_exactly_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Register a client and submit 1 update via HTTP to a live coordinator, SIGKILL it, restart on same DB, and verify /status recovers."""
    import socket
    import urllib.request

    from trustfl_crypto.keys import ClientIdentity

    from tests.request_auth_helpers import signed_headers


    db_url = _require_pg_url()
    # The coordinator validates the key, so the client needs a real Ed25519 identity.
    client_id = f"c-sigkill-{uuid.uuid4().hex[:8]}"
    client_identity = ClientIdentity.generate(client_id)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    fed_id = f"fed-sigkill-{port}"
    admin_key = "test-admin-key-sigkill"
    env = _subprocess_env(db_url, tmp_path)
    env["COORDINATOR_PORT"] = str(port)
    env["FL_FEDERATION_ID"] = fed_id
    env["API_ADMIN_KEY"] = admin_key
    # Real authentication: signed v2 requests and an operator-provisioned enrollment allowlist,
    # not the legacy shared-token switch (COORDINATOR_INSECURE_DEV_AUTH).
    env["COORDINATOR_ENROLLMENT_ALLOWLIST"] = json.dumps(
        {client_id: client_identity.public_key_b64}
    )
    # A single client must be enough to activate round 1, otherwise /submit is rejected as "round not active".
    env["FL_MIN_CLIENTS"] = "1"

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

    def _post_json(base_url: str, path: str, payload: dict) -> dict:
        # Sign the exact bytes that are sent (protocol v2 binds the request body).
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}{path}",
            data=data,
            headers=signed_headers(client_identity, "POST", path, data),
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            return json.loads(resp.read().decode("utf-8"))

    def _get_status(base_url: str) -> dict:
        req = urllib.request.Request(
            f"{base_url}/status",
            headers={"Authorization": f"Bearer {admin_key}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            return json.loads(resp.read().decode("utf-8"))

    base_url = f"http://127.0.0.1:{port}"
    proc = _start()
    try:
        _wait_health(base_url)

        registration_nonce = uuid.uuid4().hex
        registration_proof = b"|".join(
            (
                b"trustfl-registration-v1",
                client_id.encode(),
                client_identity.public_key_b64.encode(),
                registration_nonce.encode(),
            )
        )
        reg_resp = _post_json(
            base_url,
            "/register",
            {
                "client_id": client_id,
                "capabilities": {
                    "public_key": client_identity.public_key_b64,
                    "registration_nonce": registration_nonce,
                    "registration_signature": base64.b64encode(
                        client_identity.sign(registration_proof)
                    ).decode(),
                },
            },
        )
        assert reg_resp.get("accepted") is True, f"Register failed: {reg_resp}"

        submit_resp = _post_json(
            base_url,
            "/submit",
            {
                "client_id": client_id,
                "round_id": 1,
                "parameters": [[1.0, 2.0]],
                "num_examples": 10,
                "metrics": {"loss": 0.5},
                "metadata": {"nonce": "nonce-sigkill-1"},
            },
        )
        assert submit_resp.get("accepted") is True, f"Submit failed: {submit_resp}"

        pre_kill_status = _get_status(base_url)
        # Aggregation may or may not have run yet, so round 1 or 2 are both sane here.
        assert pre_kill_status.get("current_round") in (1, 2), f"Unexpected pre-kill status: {pre_kill_status}"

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
        # The restarted coordinator must finish the round from the persisted update, not lose it
        # and not apply it twice: round 1 appears in the history exactly once, with one client.
        restored_status: dict = {}
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            restored_status = _get_status(base_url)
            if restored_status.get("round_history"):
                break
            time.sleep(0.5)
        history = restored_status.get("round_history") or []
        assert [h.get("round") for h in history] == [1], (
            f"Round 1 must be completed exactly once after recovery, got: {restored_status}"
        )
        assert history[0].get("num_successful_clients") == 1, f"Unexpected history: {history}"
        assert restored_status.get("current_round") in (1, 2), f"Unexpected status: {restored_status}"
    finally:
        if proc2.poll() is None:
            proc2.terminate()
            try:
                proc2.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc2.kill()
                proc2.wait(timeout=5)

    # Verify the federation, client, round, and single update record in Postgres are intact after SIGKILL + restart.
    p = _persistence_on(db_url, fed_id, monkeypatch)
    with p._session() as db:
        fed = db.query(p.Federation).filter_by(id=fed_id).first()
        assert fed is not None, f"Federation {fed_id} not found after restart"
        client_count = db.query(p.Client).filter_by(federation_id=fed_id).count()
        assert client_count == 1, f"Expected 1 client for {fed_id}, got {client_count}"
        round_obj = db.query(p.Round).filter_by(federation_id=fed_id, round_number=1).first()
        assert round_obj is not None, f"Round 1 for {fed_id} not found after restart"
        update_count = db.query(p.Update).filter_by(round_id=round_obj.id).count()
        assert update_count == 1, f"Expected 1 update for {fed_id} round 1, got {update_count}"


@pytest.mark.timeout(90)
def test_standby_takes_over_and_old_leader_is_fenced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Start leader and standby against Postgres; kill leader and verify standby takes lease, increments fencing token, and fences old leader."""
    from sqlalchemy import create_engine, text

    db_url = _require_pg_url()
    base_env = _subprocess_env(db_url, tmp_path)
    fed_id = base_env["FL_FEDERATION_ID"]

    standby_env = dict(base_env)
    standby_env["COORDINATOR_STANDBY"] = "true"

    engine = create_engine(db_url)

    # Start the leader alone and only launch the standby once the leader really holds the lease.
    # Starting both at once is a race: if the standby wins it, the "leader" exits instead.
    leader = subprocess.Popen([sys.executable, "-m", "apps.coordinator.main"], env=base_env)
    standby = None
    try:
        lease_before = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            with engine.connect() as conn:
                row = conn.execute(
                    text(
                        "SELECT holder_id, fencing_token FROM coordinator_leases "
                        "WHERE federation_id = :fed_id"
                    ),
                    {"fed_id": fed_id},
                ).first()
                if row is not None:
                    lease_before = row
                    old_holder = row[0]
                    token_before = int(row[1])
                    break
            time.sleep(0.2)
        assert lease_before is not None, f"Leader did not acquire lease for {fed_id}"
        assert leader.poll() is None, "Leader exited before the standby was started"

        standby = subprocess.Popen([sys.executable, "-m", "apps.coordinator.main"], env=standby_env)
        time.sleep(2.0)
        assert standby.poll() is None, "Standby exited unexpectedly while leader held lease"

        os.kill(leader.pid, signal.SIGKILL)
        leader.wait(timeout=5)

        lease_after = None
        takeover_deadline = time.monotonic() + int(base_env["COORDINATOR_LEASE_TTL_SECONDS"]) + 12.0
        while time.monotonic() < takeover_deadline:
            with engine.connect() as conn:
                row = conn.execute(
                    text(
                        "SELECT holder_id, fencing_token FROM coordinator_leases "
                        "WHERE federation_id = :fed_id"
                    ),
                    {"fed_id": fed_id},
                ).first()
                if row is not None and row[0] != old_holder:
                    lease_after = row
                    break
            time.sleep(0.2)
        assert standby.poll() is None, "Standby failed during takeover window"
        assert lease_after is not None, f"Standby did not take over the lease for {fed_id}"
        assert int(lease_after[1]) > token_before, (
            f"Expected fencing_token > {token_before}, got {lease_after[1]}"
        )

        # Verify the old leader's stale fencing token is rejected.
        stale_leader = _persistence_on(db_url, fed_id, monkeypatch)
        stale_leader.fencing_token = token_before
        with pytest.raises(RuntimeError, match="Stale coordinator fencing token"):
            with stale_leader._session() as db:
                stale_leader.assert_fencing_token(db)
    finally:
        for proc in (leader, standby):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


@pytest.mark.timeout(90)
def test_duplicate_submit_counted_once(monkeypatch: pytest.MonkeyPatch):
    """Verify duplicate submit for the same (round, client) is rejected in Postgres."""
    from sqlalchemy.exc import IntegrityError

    db_url = _require_pg_url()
    fed_id = f"fed-dup-{int(time.time() * 1000)}"
    monkeypatch.setenv("COORDINATOR_LEASE_TTL_SECONDS", "10")
    client_id = f"c-dup-{uuid.uuid4().hex[:8]}"
    upd1, upd2 = f"upd-{client_id}-1", f"upd-{client_id}-2"
    p = _persistence_on(db_url, fed_id, monkeypatch)
    assert p.acquire_lease() is True
    try:
        p.ensure_federation(min_clients=2, max_rounds=1)
        p.register_client(client_id, f"pub-{client_id}", {})
        p.start_round(round_number=1, model_version="v1")
        p.record_update(
            update_id=upd1,
            client_id=client_id,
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
                update_id=upd2,
                client_id=client_id,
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
