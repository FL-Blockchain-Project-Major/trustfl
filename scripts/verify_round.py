#!/usr/bin/env python3
"""Standalone CLI to verify a TrustFL round's Merkle root."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def _load_merkle_tree():
    """Load MerkleTree straight from its file, using the standard library only.

    This is an operator tool that must run on a bare machine (the CI runner, an auditor's
    laptop). Importing the ``trustfl_crypto`` package would pull in ``cryptography`` and the
    rest of the project's dependencies, so load the one dependency-free module by path.
    """
    path = Path(__file__).resolve().parents[1] / "packages" / "crypto" / "trustfl_crypto" / "merkle.py"
    name = "trustfl_merkle_standalone"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module.MerkleTree


MerkleTree = _load_merkle_tree()


def _fetch_json(url: str, api_key: str | None) -> dict:
    # The API authenticates with `Authorization: Bearer <key>` only.
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} from {url}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"cannot fetch {url}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify TrustFL round Merkle root")
    parser.add_argument("--round-id", type=int, required=True)
    parser.add_argument("--expected-root", default=None)
    parser.add_argument("--hashes", nargs="+", default=None, help="Accepted update hashes")
    parser.add_argument("--api-url", default=None, help="API base URL (e.g. http://localhost:8000)")
    parser.add_argument("--federation-id", default="fed-default", help="Federation ID")
    parser.add_argument("--api-key", default=None, help="API key (defaults to API_ADMIN_KEY env)")
    parser.add_argument("--rpc-url", default=None, help="Optional Ethereum RPC URL for on-chain check")
    parser.add_argument(
        "--round-registry-address",
        default=None,
        help="Optional TrainingRoundRegistry address for on-chain check",
    )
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
    try:
        rnd_resp = _fetch_json(f"{base}/rounds/{full_round_id}", api_key)
    except RuntimeError as exc:
        print(f"FAIL round={full_round_id}: {exc}", file=sys.stderr)
        return 1
    rnd_data = rnd_resp.get("data") or {}
    stored_root = args.expected_root or rnd_data.get("merkle_root")
    if not stored_root:
        print(f"FAIL round={full_round_id}: no merkle_root stored", file=sys.stderr)
        return 1

    try:
        upd_resp = _fetch_json(f"{base}/updates/round/{full_round_id}", api_key)
    except RuntimeError as exc:
        print(f"FAIL round={full_round_id}: {exc}", file=sys.stderr)
        return 1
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
    if args.rpc_url and args.round_registry_address:
        from web3 import Web3

        w3 = Web3(Web3.HTTPProvider(args.rpc_url))
        abi = [
            {
                "inputs": [{"internalType": "uint256", "name": "roundId", "type": "uint256"}],
                "name": "getRoundMerkleRoot",
                "outputs": [{"internalType": "bytes32", "name": "", "type": "bytes32"}],
                "stateMutability": "view",
                "type": "function",
            }
        ]
        contract = w3.eth.contract(
            address=Web3.to_checksum_address(args.round_registry_address), abi=abi
        )
        on_chain_hex = bytes(contract.functions.getRoundMerkleRoot(args.round_id).call()).hex()
        if on_chain_hex != stored_root:
            print(
                f"FAIL round={full_round_id}: on-chain {on_chain_hex} != stored {stored_root}",
                file=sys.stderr,
            )
            return 1
    print(f"OK round={full_round_id}: root={tree.root_hex} ({len(leaves)} updates)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
