#!/usr/bin/env python3
"""Merge JSON lines mapping client IDs to Ed25519 public keys into an allowlist file.

Each input line must be a JSON object such as:
    {"client_001": "<base64-encoded-32-byte-ed25519-public-key>"}

Validates that every key decodes strictly to exactly 32 bytes and that client
IDs and public keys are unique.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import sys
from pathlib import Path


def _decode_ed25519_pubkey(key_b64: str) -> bytes:
    if not isinstance(key_b64, str) or not key_b64:
        raise ValueError("public key must be a non-empty base64 string")
    try:
        raw = base64.b64decode(key_b64.encode("ascii"), validate=True)
    except (ValueError, binascii.Error, UnicodeEncodeError) as exc:
        raise ValueError(f"invalid base64 public key: {exc}") from exc
    if len(raw) != 32:
        raise ValueError(f"Ed25519 public key must decode to exactly 32 bytes (got {len(raw)})")
    return raw


def build_allowlist(lines: list[str]) -> dict[str, str]:
    allowlist: dict[str, str] = {}
    seen_keys: set[str] = set()
    for lineno, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"line {lineno}: invalid JSON ({exc})") from exc
        if not isinstance(entry, dict) or not entry:
            raise ValueError(f"line {lineno}: expected non-empty JSON object")
        for client_id, key_b64 in entry.items():
            if not isinstance(client_id, str) or not client_id.strip():
                raise ValueError(f"line {lineno}: client ID must be a non-empty string")
            if client_id in allowlist:
                raise ValueError(f"duplicate client ID: {client_id!r}")
            _decode_ed25519_pubkey(key_b64)
            if key_b64 in seen_keys:
                raise ValueError(f"duplicate public key for client {client_id!r}")
            allowlist[client_id] = key_b64
            seen_keys.add(key_b64)
    if not allowlist:
        raise ValueError("no client entries provided")
    return allowlist


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination path for merged allowlist.json",
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        type=Path,
        help="Input files containing JSON lines (reads stdin when omitted)",
    )
    args = parser.parse_args(argv)

    lines: list[str] = []
    if args.inputs:
        for path in args.inputs:
            lines.extend(path.read_text(encoding="utf-8").splitlines())
    else:
        lines.extend(sys.stdin.read().splitlines())

    allowlist = build_allowlist(lines)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(allowlist, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {len(allowlist)} client key(s) to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
