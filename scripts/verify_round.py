#!/usr/bin/env python3
"""Standalone CLI to verify a TrustFL round's Merkle root."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

from packages.crypto.trustfl_crypto.merkle import MerkleTree


def _fetch_json(url: str, api_key: str | None) -> dict:
    headers = {"Accept": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify TrustFL round Merkle root")
    parser.add_argument("--round-id", type=int, required=True)
    parser.add_argument("--expected-root", default=None)
    parser.add_argument("--hashes", nargs="+", default=None, help="Accepted update hashes")
    parser.add_argument("--api-url", default=None, help="API base URL (e.g. http://localhost:8000)")
    parser.add_argument("--federation-id", default="fed-default", help="Federation ID")
    parser.add_argument("--api-key", default=None, help="API key (defaults to API_ADMIN_KEY env)")
    args = parser.parse_args(argv)

    if args.hashes:
        if not args.expected_root:
            print("FAIL: --expected-root is required with --hashes", file=sys.stderr)
            return 1
        tree = MerkleTree(args.hashes)
        if tree.root_hex != args.expected_root:
            print(
                f"FAIL round={args.round_id}: computed {tree.root_hex} != expected {args.expected_root}",
                file=sys.stderr,
            )
            return 1
        print(f"OK round={args.round_id}: root={tree.root_hex} ({len(args.hashes)} updates)")
        return 0

    if not args.api_url:
        print("FAIL: either --hashes or --api-url must be provided", file=sys.stderr)
        return 1

    api_key = args.api_key or os.getenv("API_ADMIN_KEY")
    base = args.api_url.rstrip("/")
    full_round_id = f"{args.federation_id}_round{args.round_id}"
    rnd_resp = _fetch_json(f"{base}/rounds/{full_round_id}", api_key)
    rnd_data = rnd_resp.get("data") or {}
    stored_root = args.expected_root or rnd_data.get("merkle_root")
    if not stored_root:
        print(f"FAIL round={full_round_id}: no merkle_root stored", file=sys.stderr)
        return 1

    upd_resp = _fetch_json(f"{base}/updates/round/{full_round_id}", api_key)
    updates = upd_resp.get("data") or []
    accepted = [u for u in updates if str(u.get("status", "")).upper() in {"AGGREGATED", "VERIFIED"}]
    if not accepted:
        print(f"FAIL round={full_round_id}: no accepted updates found", file=sys.stderr)
        return 1

    leaves = [str(u.get("artifact_hash") or u.get("id") or u.get("client_id", "")) for u in accepted]
    tree = MerkleTree(leaves)
    if tree.root_hex != stored_root:
        print(
            f"FAIL round={full_round_id}: computed {tree.root_hex} != stored {stored_root}",
            file=sys.stderr,
        )
        return 1
    print(f"OK round={full_round_id}: root={tree.root_hex} ({len(leaves)} updates)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
