import time

import pytest

from apps.coordinator.network.request_auth import (
    PerClientConcurrencyLimiter,
    body_sha256_hex,
    build_request_signature_payload,
    read_body_with_deadline,
    verify_client_id_binding,
)


def test_slow_loris_hits_wall_clock_deadline():
    def slow_chunk(_n: int) -> bytes:
        time.sleep(0.05)
        return b"a"

    with pytest.raises(TimeoutError, match="wall-clock deadline"):
        read_body_with_deadline(
            slow_chunk,
            content_length=10,
            max_bytes=1024,
            total_timeout_seconds=0.06,
            chunk_size=1,
        )


def test_per_client_concurrency_limiter_isolates_clients():
    limiter = PerClientConcurrencyLimiter(max_per_client=1)
    assert limiter.acquire("slow-client") is True
    assert limiter.acquire("slow-client") is False
    assert limiter.acquire("other-client") is True
    limiter.release("slow-client")
    assert limiter.acquire("slow-client") is True


def test_request_signature_covers_body_sha256_and_client_binding():
    digest = body_sha256_hex(b'{"client_id":"c1"}')
    payload = build_request_signature_payload("POST", "/submit", "1700000000", "n1", digest)
    assert digest.encode("utf-8") in payload
    assert verify_client_id_binding("c1", "c1") is True
    assert verify_client_id_binding("c1", "c2") is False
