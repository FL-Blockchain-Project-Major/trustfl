import hashlib

import pytest

from apps.coordinator.zkp_verifier import verify_vkey_sha256


def test_vkey_pinning_accepts_matching_sha256_and_rejects_mismatch(tmp_path):
    vkey = tmp_path / "verification_key.json"
    vkey.write_bytes(b'{"protocol":"groth16"}')
    expected = hashlib.sha256(b'{"protocol":"groth16"}').hexdigest()

    verify_vkey_sha256(str(vkey), expected)

    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        verify_vkey_sha256(str(vkey), "00" * 32)


def test_zkp_verifier_init_refuses_tampered_vkey(monkeypatch, tmp_path):
    from apps.coordinator.zkp_verifier import ZKPVerifier

    vkey = tmp_path / "verification_key.json"
    vkey.write_bytes(b'{"protocol":"groth16","tampered":true}')
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", "true")
    monkeypatch.setenv("ZKP_VKEY_PATH", str(vkey))
    monkeypatch.setenv("ZKP_VKEY_SHA256", "00" * 32)

    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        ZKPVerifier()
