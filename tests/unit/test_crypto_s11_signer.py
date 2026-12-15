import os
import stat

from packages.crypto.trustfl_crypto.key_signer import EncryptedFileSigner


def test_encrypted_file_signer_creates_0600_and_roundtrips(tmp_path):
    key_path = tmp_path / "client.enc.json"
    signer = EncryptedFileSigner(key_path, passphrase="correct-horse-battery-staple")
    mode = stat.S_IMODE(os.stat(key_path).st_mode)
    assert mode == 0o600

    sig = signer.sign(b"hello trustfl")
    assert isinstance(sig, str) and len(sig) > 0

    reloaded = EncryptedFileSigner(key_path, passphrase="correct-horse-battery-staple")
    assert reloaded.public_key_b64 == signer.public_key_b64
    assert reloaded.key_id == signer.key_id
