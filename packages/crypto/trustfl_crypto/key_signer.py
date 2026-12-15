from __future__ import annotations

import base64
import json
import os
from abc import ABC, abstractmethod
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


class Signer(ABC):
    """Abstract signing interface for coordinator and client identities."""

    @property
    @abstractmethod
    def key_id(self) -> str:
        """Unique identifier for this signing key."""

    @property
    @abstractmethod
    def public_key_b64(self) -> str:
        """Base64-encoded public key."""

    @abstractmethod
    def sign(self, message: bytes) -> str:
        """Sign message bytes and return base64-encoded signature."""


class EncryptedFileSigner(Signer):
    """Ed25519 signer backed by an encrypted-at-rest file (0o600)."""

    def __init__(self, path: str | Path, passphrase: str) -> None:
        if not passphrase:
            raise ValueError("Passphrase is required for EncryptedFileSigner")
        self._path = Path(path)
        self._passphrase = passphrase
        self._private_key = self._load_or_create()

    @staticmethod
    def _derive_key(passphrase: str, salt: bytes) -> bytes:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=100_000,
        )
        return kdf.derive(passphrase.encode("utf-8"))

    def _load_or_create(self) -> Ed25519PrivateKey:
        if self._path.exists():
            envelope = json.loads(self._path.read_text(encoding="utf-8"))
            salt = base64.b64decode(envelope["salt"])
            nonce = base64.b64decode(envelope["nonce"])
            ct = base64.b64decode(envelope["ciphertext"])
            aes = AESGCM(self._derive_key(self._passphrase, salt))
            raw_priv = aes.decrypt(nonce, ct, None)
            return Ed25519PrivateKey.from_private_bytes(raw_priv)

        priv = Ed25519PrivateKey.generate()
        raw_priv = priv.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption(),
        )
        salt = os.urandom(16)
        nonce = os.urandom(12)
        aes = AESGCM(self._derive_key(self._passphrase, salt))
        ct = aes.encrypt(nonce, raw_priv, None)
        payload = json.dumps(
            {
                "version": 1,
                "kdf": "pbkdf2-sha256",
                "salt": base64.b64encode(salt).decode("ascii"),
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "ciphertext": base64.b64encode(ct).decode("ascii"),
            }
        ).encode("utf-8")

        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
        return priv

    @property
    def key_id(self) -> str:
        return self.public_key_b64[:16]

    @property
    def public_key_b64(self) -> str:
        raw = self._private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return base64.b64encode(raw).decode("ascii")

    def sign(self, message: bytes) -> str:
        sig = self._private_key.sign(message)
        return base64.b64encode(sig).decode("ascii")
