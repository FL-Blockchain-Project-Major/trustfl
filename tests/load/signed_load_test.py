#!/usr/bin/env python3
"""Async Python load test using real Ed25519 v2 request signing."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import urllib.request

from packages.crypto.trustfl_crypto.identity import ClientIdentity
from packages.crypto.trustfl_crypto.protocol import build_request_signature_payload


def _signed_get(base_url: str, path: str, identity: ClientIdentity) -> tuple[int, float]:
    ts = str(int(time.time()))
    nonce = f"load-{time.time_ns()}"
    payload = build_request_signature_payload(
        method="GET",
        path=path,
        client_id=identity.client_id,
        timestamp=ts,
        nonce=nonce,
        body=b"",
    )
    sig = identity.sign_bytes(payload)
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}",
        headers={
            "X-TrustFL-Protocol-Version": "2",
            "X-TrustFL-Client-ID": identity.client_id,
            "X-TrustFL-Timestamp": ts,
            "X-TrustFL-Nonce": nonce,
            "X-TrustFL-Signature": sig,
        },
    )
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            _ = resp.read()
            return resp.status, (time.monotonic() - start) * 1000.0
    except Exception:
        return 0, (time.monotonic() - start) * 1000.0


async def run_load(base_url: str, concurrency: int, requests_per_worker: int) -> dict:
    identities = [ClientIdentity.generate(f"load-client-{i}") for i in range(concurrency)]
    latencies: list[float] = []
    errors = 0

    async def worker(ident: ClientIdentity) -> None:
        nonlocal errors
        for _ in range(requests_per_worker):
            code, ms = await asyncio.to_thread(_signed_get, base_url, "/status", ident)
            latencies.append(ms)
            if code not in {200, 401, 403}:
                errors += 1

    await asyncio.gather(*(worker(i) for i in identities))
    latencies.sort()
    p95 = latencies[int(len(latencies) * 0.95) - 1] if latencies else 0.0
    return {
        "total": len(latencies),
        "errors": errors,
        "error_rate": errors / len(latencies) if latencies else 1.0,
        "p95_ms": round(p95, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8090")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--requests", type=int, default=10)
    args = parser.parse_args()
    result = asyncio.run(run_load(args.url, args.concurrency, args.requests))
    print(json.dumps(result))
    return 0 if result["error_rate"] < 0.05 else 1


if __name__ == "__main__":
    raise SystemExit(main())
