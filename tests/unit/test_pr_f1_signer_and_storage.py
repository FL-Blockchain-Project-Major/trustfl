from __future__ import annotations

import base64
import logging
import os
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag

from apps.client.network.agent import DistributedClientAgent
from packages.crypto.trustfl_crypto.key_signer import VaultTransitSigner, build_signer_from_env
from packages.storage.trustfl_storage.client import LocalStorageClient


def test_build_signer_warns_in_production_with_allow_file_keys(monkeypatch, tmp_path: Path, caplog):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("VAULT_ADDR", raising=False)
    monkeypatch.delenv("VAULT_TOKEN", raising=False)
    monkeypatch.delenv("TRUSTFL_ALLOW_FILE_KEYS", raising=False)
    with pytest.raises(RuntimeError, match="Refusing plain file signer backend"):
        build_signer_from_env(tmp_path / "k.enc")

    monkeypatch.setenv("TRUSTFL_ALLOW_FILE_KEYS", "true")
    with caplog.at_level(logging.WARNING):
        signer = build_signer_from_env(tmp_path / "k.enc")
    assert signer is not None
    assert any("TRUSTFL_ALLOW_FILE_KEYS=true" in rec.message for rec in caplog.records)


def test_client_agent_wires_request_signer(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    agent = DistributedClientAgent(
        client_id="client-f1",
        coordinator_url="http://localhost:8090",
        train_fn=lambda *_a, **_kw: None,
        identity_path=str(tmp_path / "id.json"),
    )
    assert hasattr(agent, "request_signer")
    assert agent.request_signer is not None
    sig = agent._sign_request(b"hello-trustfl")
    assert isinstance(sig, str) and len(sig) > 0


def test_local_storage_requires_key_in_production(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64", raising=False)
    with pytest.raises(RuntimeError, match="TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64"):
        LocalStorageClient(str(tmp_path))


def test_local_storage_encrypts_and_detects_tampering(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    dek = os.urandom(32)
    monkeypatch.setenv("TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64", base64.b64encode(dek).decode("ascii"))
    store = LocalStorageClient(str(tmp_path))
    plaintext = b"secret-model-weights-v1"
    meta = store.save_artifact(plaintext, model_version="v1", round_id=1, client_id="c1")

    disk_path = Path(meta.uri.removeprefix("file://"))
    disk_bytes = disk_path.read_bytes()
    assert disk_bytes != plaintext
    assert plaintext not in disk_bytes

    assert store.load_artifact(meta.uri, meta.sha256_hash) == plaintext

    # Tamper with ciphertext -> decryption must fail
    tampered = bytearray(disk_bytes)
    tampered[-1] ^= 0xFF
    disk_path.write_bytes(bytes(tampered))
    with pytest.raises(InvalidTag):
        store.load_artifact(meta.uri, meta.sha256_hash)

    # Path traversal rejected by SafeLocalArtifactStore
    with pytest.raises(ValueError, match="escapes artifact store root"):
        store.load_artifact(f"file://{tmp_path.parent}/evil.bin", meta.sha256_hash)


def test_vault_transit_signer_integration():
    vault_addr = os.getenv("VAULT_ADDR")
    vault_token = os.getenv("VAULT_TOKEN")
    if not vault_addr or not vault_token:
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires VAULT_ADDR and VAULT_TOKEN for Vault transit test")
        pytest.skip("BLOCKED-ON-HUMAN: VAULT_ADDR/VAULT_TOKEN not configured")
    signer = VaultTransitSigner(vault_addr=vault_addr, token=vault_token)
    sig = signer.sign(b"trustfl-vault-test")
    assert isinstance(sig, str) and len(sig) > 0
