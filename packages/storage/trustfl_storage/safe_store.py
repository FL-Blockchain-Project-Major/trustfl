from __future__ import annotations

import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class SafeLocalArtifactStore:
    """Path-confined, atomic local artifact store with size caps."""

    def __init__(self, root_dir: str | Path, max_artifact_bytes: int = 128 * 1024 * 1024) -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_artifact_bytes = int(max_artifact_bytes)

    def _resolve_confined(self, rel_or_uri: str) -> Path:
        if rel_or_uri.startswith("file://"):
            raise ValueError("Arbitrary file:// URIs are forbidden")
        candidate = (self.root / rel_or_uri).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError(f"Path '{rel_or_uri}' escapes artifact store root")
        return candidate

    def write_atomic(self, rel_path: str, data: bytes) -> Path:
        if len(data) > self.max_artifact_bytes:
            raise ValueError(f"Artifact size {len(data)} exceeds cap {self.max_artifact_bytes}")
        target = self._resolve_confined(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".tmp_art_")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return target

    def load_artifact(self, rel_path: str) -> bytes:
        target = self._resolve_confined(rel_path)
        size = target.stat().st_size
        if size > self.max_artifact_bytes:
            raise ValueError(f"Artifact size {size} exceeds cap {self.max_artifact_bytes}")
        return target.read_bytes()


def encrypt_artifact_envelope(data: bytes, dek: bytes) -> bytes:
    """Encrypt artifact bytes with AES-256-GCM (12-byte nonce prefix)."""
    if len(dek) != 32:
        raise ValueError("DEK must be 32 bytes")
    nonce = os.urandom(12)
    return nonce + AESGCM(dek).encrypt(nonce, data, None)


def decrypt_artifact_envelope(ciphertext: bytes, dek: bytes) -> bytes:
    """Decrypt AES-256-GCM artifact envelope."""
    if len(ciphertext) < 13:
        raise ValueError("Invalid encrypted artifact envelope")
    nonce, body = ciphertext[:12], ciphertext[12:]
    return AESGCM(dek).decrypt(nonce, body, None)
