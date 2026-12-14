import os

import pytest

from packages.storage.trustfl_storage.safe_store import (
    SafeLocalArtifactStore,
    decrypt_artifact_envelope,
    encrypt_artifact_envelope,
)


def test_safe_store_rejects_traversal_file_uri_and_oversize(tmp_path):
    store = SafeLocalArtifactStore(tmp_path, max_artifact_bytes=16)

    with pytest.raises(ValueError, match="file://"):
        store.load_artifact("file:///etc/passwd")

    with pytest.raises(ValueError, match="escapes"):
        store.load_artifact("../outside.bin")

    with pytest.raises(ValueError, match="exceeds cap"):
        store.write_atomic("big.bin", b"x" * 32)

    store.write_atomic("ok.bin", b"hello")
    assert store.load_artifact("ok.bin") == b"hello"


def test_artifact_envelope_encryption_roundtrip():
    dek = os.urandom(32)
    ct = encrypt_artifact_envelope(b"secret-weights", dek)
    assert ct != b"secret-weights"
    assert decrypt_artifact_envelope(ct, dek) == b"secret-weights"
