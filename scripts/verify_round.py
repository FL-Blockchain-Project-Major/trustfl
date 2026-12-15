#!/usr/bin/env python3
"""Standalone CLI to verify a TrustFL round's Merkle root."""

from __future__ import annotations

import argparse
import sys

from packages.crypto.trustfl_crypto.merkle import MerkleTree


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify TrustFL round Merkle root")
    parser.add_argument("--round-id", type=int, required=True)
    parser.add_argument("--expected-root", required=True)
    parser.add_argument("--hashes", nargs="+", required=True, help="Accepted update hashes")
    args = parser.parse_args(argv)

    tree = MerkleTree(args.hashes)
    if tree.root_hex != args.expected_root:
        print(
            f"FAIL round={args.round_id}: computed {tree.root_hex} != expected {args.expected_root}",
            file=sys.stderr,
        )
        return 1
    print(f"OK round={args.round_id}: root={tree.root_hex} ({len(args.hashes)} updates)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
