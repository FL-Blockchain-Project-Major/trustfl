from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable


def body_sha256_hex(body: bytes) -> str:
    """Return lowercase hex SHA-256 digest of request body bytes."""
    return hashlib.sha256(body).hexdigest()


def build_request_signature_payload(
    method: str,
    path: str,
    timestamp: str,
    nonce: str,
    body_sha256: str,
) -> bytes:
    """Canonical signed string covering method, path, timestamp, nonce, and body SHA-256."""
    canonical = f"{method.upper()}\n{path}\n{timestamp}\n{nonce}\n{body_sha256}"
    return canonical.encode("utf-8")


def verify_client_id_binding(header_client_id: str, body_client_id: str) -> bool:
    """Ensure authenticated header client_id matches the JSON body client_id."""
    return bool(header_client_id) and header_client_id == body_client_id


def read_body_with_deadline(
    read_chunk: Callable[[int], bytes],
    content_length: int,
    max_bytes: int,
    total_timeout_seconds: float,
    chunk_size: int = 65536,
) -> bytes:
    """Read request body enforcing both max_bytes and a total wall-clock deadline."""
    if content_length < 0 or content_length > max_bytes:
        raise ValueError(f"Content-Length {content_length} exceeds limit {max_bytes}")

    deadline = time.monotonic() + total_timeout_seconds
    chunks: list[bytes] = []
    remaining = content_length
    while remaining > 0:
        if time.monotonic() > deadline:
            raise TimeoutError("Request body read exceeded total wall-clock deadline")
        to_read = min(chunk_size, remaining)
        chunk = read_chunk(to_read)
        if not chunk:
            raise EOFError("Unexpected EOF while reading request body")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


class PerClientConcurrencyLimiter:
    """Bounded per-client concurrency guard for /submit."""

    def __init__(self, max_per_client: int = 2) -> None:
        self._max = max_per_client
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}

    def acquire(self, client_id: str) -> bool:
        with self._lock:
            cur = self._counts.get(client_id, 0)
            if cur >= self._max:
                return False
            self._counts[client_id] = cur + 1
            return True

    def release(self, client_id: str) -> None:
        with self._lock:
            cur = self._counts.get(client_id, 0)
            if cur <= 1:
                self._counts.pop(client_id, None)
            else:
                self._counts[client_id] = cur - 1
