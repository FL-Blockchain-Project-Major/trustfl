from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from apps.coordinator.network.server import CoordinatorServer
from packages.crypto.trustfl_crypto.key_signer import VaultTransitSigner


def test_coordinator_server_refuses_file_signer_in_production(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("COORDINATOR_SIGNER_KEY_PATH", str(tmp_path / "coord.enc"))
    monkeypatch.delenv("TRUSTFL_SIGNER_BACKEND", raising=False)
    monkeypatch.delenv("VAULT_ADDR", raising=False)
    monkeypatch.delenv("VAULT_TOKEN", raising=False)
    monkeypatch.delenv("TRUSTFL_ALLOW_FILE_KEYS", raising=False)
    with pytest.raises(RuntimeError, match="Refusing plain file signer backend"):
        CoordinatorServer("127.0.0.1", 0, min_clients=1, num_rounds=1)


def test_coordinator_server_allows_file_signer_with_override(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("COORDINATOR_SIGNER_KEY_PATH", str(tmp_path / "coord.enc"))
    monkeypatch.setenv("TRUSTFL_ALLOW_FILE_KEYS", "true")
    monkeypatch.delenv("TRUSTFL_SIGNER_BACKEND", raising=False)
    monkeypatch.delenv("VAULT_ADDR", raising=False)
    monkeypatch.delenv("VAULT_TOKEN", raising=False)
    server = CoordinatorServer("127.0.0.1", 0, min_clients=1, num_rounds=1, require_zkp=False)
    assert server.signer is not None


def test_vault_transit_sign_and_verify_ed25519():
    vault_addr = os.getenv("VAULT_ADDR")
    vault_token = os.getenv("VAULT_TOKEN")
    if not vault_addr or not vault_token:
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires VAULT_ADDR and VAULT_TOKEN for Vault transit test")
        pytest.skip("BLOCKED-ON-HUMAN: VAULT_ADDR/VAULT_TOKEN not configured")
    key_name = os.getenv("COORDINATOR_VAULT_KEY_NAME", "trustfl-coordinator")
    signer = VaultTransitSigner(vault_addr=vault_addr, token=vault_token, key_name=key_name)
    msg = b"trustfl-pr-g1-vault-verify"
    sig_bytes = base64.b64decode(signer.sign(msg))
    pub_bytes = base64.b64decode(signer.public_key_b64)
    Ed25519PublicKey.from_public_bytes(pub_bytes).verify(sig_bytes, msg)
