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
