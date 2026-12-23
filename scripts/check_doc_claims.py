#!/usr/bin/env python3
"""Fail if README.md or SECURITY.md contains overclaimed phrases."""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOC_FILES = [ROOT / "README.md", ROOT / "SECURITY.md"]

BANNED_PHRASES = [
    "production-ready",
    "production ready",
    "mandatory verifier boundary",
    "CLIENT_KEY_STORE=kms",
    "Production requires an external KMS",
]


def main() -> int:
    errors: list[str] = []
    for doc in DOC_FILES:
        if not doc.exists():
            continue
        text = doc.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            lower = line.lower()
            for phrase in BANNED_PHRASES:
                if phrase.lower() in lower:
                    errors.append(f"{doc.name}:{lineno}: banned phrase {phrase!r}")
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print("Doc claim check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
