#!/usr/bin/env python3
"""Generate an Ed25519 client identity file (mode 600) and print only the public key and client ID."""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--out", type=Path, required=True, help="Output identity JSON path (mode 600)")
    args = parser.parse_args()

    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    priv_b64 = base64.b64encode(
        priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    ).decode("ascii")
    pub_b64 = base64.b64encode(
        pub.public_bytes(Encoding.Raw, PublicFormat.Raw)
    ).decode("ascii")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "client_id": args.client_id,
        "private_key_b64": priv_b64,
        "public_key_b64": pub_b64,
    }
    args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(args.out, 0o600)

    print(json.dumps({"client_id": args.client_id, "public_key_b64": pub_b64}))


if __name__ == "__main__":
    main()
