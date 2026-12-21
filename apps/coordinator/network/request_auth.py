"""Compatibility re-export; the implementation lives in ``trustfl_crypto.request_auth``.

It moved to the shared crypto package because the client image does not ship
``apps/coordinator`` (the client imports these helpers to sign requests).
"""

from trustfl_crypto.request_auth import (
    PerClientConcurrencyLimiter,
    body_sha256_hex,
    build_request_signature_payload,
    read_body_with_deadline,
    verify_client_id_binding,
)

__all__ = [
    "PerClientConcurrencyLimiter",
    "body_sha256_hex",
    "build_request_signature_payload",
    "read_body_with_deadline",
    "verify_client_id_binding",
]
