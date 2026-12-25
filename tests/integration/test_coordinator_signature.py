from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest


@pytest.mark.timeout(90)
def test_coordinator_main_starts_without_import_error(tmp_path: Path):
    """Smoke-check that `python -m apps.coordinator.main` starts cleanly with no standby flag."""
    db_url = os.getenv("TRUSTFL_TEST_DATABASE_URL")
    if not db_url:
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires TRUSTFL_TEST_DATABASE_URL for the coordinator start test")
        pytest.skip("TRUSTFL_TEST_DATABASE_URL not configured locally")
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    py_paths = [str(repo_root), *[str(p) for p in (repo_root / "packages").iterdir() if p.is_dir()]]
    if env.get("PYTHONPATH"):
        py_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    env["ENVIRONMENT"] = "development"
    env["DATABASE_URL"] = db_url  # migrated Postgres; the default SQLite file has no tables
    env["FL_FEDERATION_ID"] = f"fed-{uuid.uuid4().hex[:8]}"
    env["COORDINATOR_LEASE_TTL_SECONDS"] = "3"
    env["COORDINATOR_PORT"] = "0"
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
        rc = proc.poll()
        if rc is not None and rc != 0:
            out, err = proc.communicate(timeout=2)
            raise AssertionError(f"coordinator exited with {rc}:\nSTDOUT:\n{out}\nSTDERR:\n{err}")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


@pytest.mark.timeout(90)
def test_coordinator_signature_round_verification():
    """Verify Vault transit signing is available in CI for round commitment signing."""
    vault_addr = os.getenv("VAULT_ADDR")
    vault_token = os.getenv("VAULT_TOKEN")
    if not vault_addr or not vault_token:
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires VAULT_ADDR and VAULT_TOKEN for signature test")
        pytest.skip("VAULT_ADDR/VAULT_TOKEN not configured locally")

    import base64

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from packages.crypto.trustfl_crypto.key_signer import VaultTransitSigner
    from packages.crypto.trustfl_crypto.merkle import build_round_commitment_bytes

    key_name = os.getenv("COORDINATOR_VAULT_KEY_NAME", "trustfl-coordinator")
    signer = VaultTransitSigner(vault_addr=vault_addr, token=vault_token, key_name=key_name)
    commitment = build_round_commitment_bytes(
        federation_id="fed-sig-test",
        round_number=1,
        merkle_root="sha256:" + "a" * 64,
        output_model_hash="sha256:" + "b" * 64,
    )
    sig_bytes = base64.b64decode(signer.sign(commitment))
    pub_bytes = base64.b64decode(signer.public_key_b64)
    Ed25519PublicKey.from_public_bytes(pub_bytes).verify(sig_bytes, commitment)

    tampered = build_round_commitment_bytes(
        federation_id="fed-sig-test",
        round_number=1,
        merkle_root="sha256:" + "c" + "a" * 63,
        output_model_hash="sha256:" + "b" * 64,
    )
    with pytest.raises(InvalidSignature):
        Ed25519PublicKey.from_public_bytes(pub_bytes).verify(sig_bytes, tampered)
