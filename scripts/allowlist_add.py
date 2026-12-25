#!/usr/bin/env python3
"""Add a client public key to the coordinator enrollment allowlist JSON, refusing duplicates."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def add_to_allowlist(allowlist_path: Path, client_id: str, public_key_b64: str) -> None:
    if allowlist_path.exists():
        data = json.loads(allowlist_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Allowlist at {allowlist_path} must be a JSON object")
    else:
        data = {}

    if client_id in data:
        raise ValueError(f"Client ID '{client_id}' already exists in {allowlist_path}")
    if public_key_b64 in data.values():
        raise ValueError(f"Public key already registered in {allowlist_path}")

    data[client_id] = public_key_b64
    allowlist_path.parent.mkdir(parents=True, exist_ok=True)
    allowlist_path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allowlist", type=Path, required=True)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--public-key-b64", required=True)
    args = parser.parse_args()
    add_to_allowlist(args.allowlist, args.client_id, args.public_key_b64)
    print(f"Added {args.client_id} to {args.allowlist}")


if __name__ == "__main__":
    main()
