"""Shared helpers for tests that call the coordinator over raw HTTP (protocol version 2)."""

from __future__ import annotations

import base64
import time
import uuid

from apps.coordinator.network.request_auth import body_sha256_hex, build_request_signature_payload


def signed_headers(identity, method: str, path: str, body: bytes) -> dict[str, str]:
    """Headers for a body-bound, signed coordinator request. Sign the exact bytes you send."""
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    payload = build_request_signature_payload(
        method, path, timestamp, nonce, body_sha256_hex(body)
    )
    return {
        "Content-Type": "application/json",
        "X-TrustFL-Protocol-Version": "2",
        "X-TrustFL-Client-ID": identity.client_id,
        "X-TrustFL-Timestamp": timestamp,
        "X-TrustFL-Nonce": nonce,
        "X-TrustFL-Signature": base64.b64encode(identity.sign(payload)).decode("ascii"),
    }
