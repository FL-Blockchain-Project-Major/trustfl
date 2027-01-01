from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from scripts.build_allowlist import build_allowlist, main


def _key(byte_val: int) -> str:
    return base64.b64encode(bytes([byte_val]) * 32).decode("ascii")


def test_build_allowlist_merges_valid_32_byte_keys(tmp_path: Path):
    k1, k2 = _key(1), _key(2)
    out = tmp_path / "allowlist.json"
    in_file = tmp_path / "keys.jsonl"
    in_file.write_text(
        json.dumps({"client_001": k1}) + "\n" + json.dumps({"client_002": k2}) + "\n",
        encoding="utf-8",
    )
    assert main(["--out", str(out), str(in_file)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == {"client_001": k1, "client_002": k2}


def test_build_allowlist_rejects_wrong_key_length_and_duplicates():
    short_key = base64.b64encode(b"\x01" * 16).decode("ascii")
    with pytest.raises(ValueError, match="32 bytes"):
        build_allowlist([json.dumps({"client_001": short_key})])

    k1 = _key(3)
    with pytest.raises(ValueError, match="duplicate client ID"):
        build_allowlist([json.dumps({"client_001": k1}), json.dumps({"client_001": _key(4)})])

    with pytest.raises(ValueError, match="duplicate public key"):
        build_allowlist([json.dumps({"client_001": k1}), json.dumps({"client_002": k1})])

    with pytest.raises(ValueError, match="invalid base64"):
        build_allowlist([json.dumps({"client_001": "not-valid-base64!!!"})])
