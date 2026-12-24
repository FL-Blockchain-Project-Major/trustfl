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


class VaultTransitSigner(Signer):
    """Ed25519 signer backed by HashiCorp Vault Transit secrets engine."""

    def __init__(self, vault_addr: str, token: str, key_name: str = "trustfl-coordinator") -> None:
        self._vault_addr = vault_addr.rstrip("/")
        self._token = token
        self._key_name = key_name
        self._cached_pub_b64: str | None = None

    @property
    def key_id(self) -> str:
        return f"vault:{self._key_name}"

    @property
    def public_key_b64(self) -> str:
        if self._cached_pub_b64 is None:
            import urllib.request

            req = urllib.request.Request(
                f"{self._vault_addr}/v1/transit/keys/{self._key_name}",
                headers={"X-Vault-Token": self._token},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))["data"]
            latest = str(data["latest_version"])
            self._cached_pub_b64 = data["keys"][latest]["public_key"]
        return self._cached_pub_b64

    def sign(self, message: bytes) -> str:
        import urllib.request

        payload = json.dumps({"input": base64.b64encode(message).decode("ascii")}).encode("utf-8")
        req = urllib.request.Request(
            f"{self._vault_addr}/v1/transit/sign/{self._key_name}",
            data=payload,
            headers={"X-Vault-Token": self._token, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            sig = json.loads(resp.read().decode("utf-8"))["data"]["signature"]
        return sig.split(":")[-1]


def build_signer_from_env(
    key_path: str | Path,
    passphrase: str | None = None,
    key_name: str = "trustfl-coordinator",
) -> Signer:
    """Build a Signer from environment configuration, refusing raw env keys in production."""
    from packages.env_safety import is_production_like

    raw_env_vars = ("COORDINATOR_PRIVATE_KEY_B64", "CLIENT_PRIVATE_KEY_B64", "TRUSTFL_PRIVATE_KEY")
    if is_production_like() and any(os.getenv(v) for v in raw_env_vars):
        if os.getenv("TRUSTFL_ALLOW_RAW_ENV_KEYS", "").lower() != "true":
            raise RuntimeError(
                "Refusing raw key material in environment variables in production "
                "(set TRUSTFL_ALLOW_RAW_ENV_KEYS=true to override)"
            )

    backend = os.getenv("TRUSTFL_SIGNER_BACKEND", "file").lower()
    vault_addr = os.getenv("VAULT_ADDR")
    vault_token = os.getenv("VAULT_TOKEN")
    if backend == "vault" or (is_production_like() and vault_addr and vault_token):
        if not vault_addr or not vault_token:
            raise RuntimeError("VAULT_ADDR and VAULT_TOKEN are required for VaultTransitSigner")
        return VaultTransitSigner(vault_addr=vault_addr, token=vault_token, key_name=key_name)

    if is_production_like():
        if os.getenv("TRUSTFL_ALLOW_FILE_KEYS", "").lower() != "true":
            raise RuntimeError(
                "Refusing plain file signer backend in production "
                "(set TRUSTFL_SIGNER_BACKEND=vault or TRUSTFL_ALLOW_FILE_KEYS=true)"
            )
        import logging

        logging.getLogger(__name__).warning(
            "SECURITY WARNING: TRUSTFL_ALLOW_FILE_KEYS=true enabled in production; "
            "using EncryptedFileSigner instead of Vault/KMS"
        )

    resolved_passphrase = passphrase or os.getenv("TRUSTFL_KEY_PASSPHRASE") or "trustfl-dev-passphrase"
    return EncryptedFileSigner(path=key_path, passphrase=resolved_passphrase)
