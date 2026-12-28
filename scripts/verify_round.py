#!/usr/bin/env python3
"""Standalone CLI to verify a TrustFL round's Merkle root."""

from __future__ import annotations

import argparse
import hashlib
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
    return module


_merkle_module = _load_merkle_tree()
MerkleTree = _merkle_module.MerkleTree
normalize_artifact_hash = _merkle_module.normalize_artifact_hash
build_round_commitment_bytes = _merkle_module.build_round_commitment_bytes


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


def _fetch_bytes(url: str, api_key: str | None = None) -> bytes:
    if url.startswith("file://"):
        return Path(url[7:]).read_bytes()
    if not url.startswith(("http://", "https://")):
        return Path(url).read_bytes()
    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} from {url}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"cannot fetch {url}: {exc}") from exc


# First four bytes of keccak256("getRoundMerkleRoot(uint256)"). The standard library has no
# Keccak, so the value is fixed here and a unit test recomputes it from the signature.
GET_ROUND_MERKLE_ROOT_SELECTOR = "5546adb9"


def _eth_call_get_round_merkle_root(rpc_url: str, registry: str, round_id: int) -> str:
    # Using JSON-RPC eth_call with stdlib urllib.request
    data = "0x" + GET_ROUND_MERKLE_ROOT_SELECTOR + f"{round_id:064x}"
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "eth_call",
            "params": [{"to": registry, "data": data}, "latest"],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"RPC call failed: {exc}") from exc
    if "error" in body:
        raise RuntimeError(f"RPC error: {body['error']}")
    result = str(body.get("result") or "")
    if result.startswith("0x"):
        result = result[2:]
    return result.lower().zfill(64)[-64:]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify TrustFL round Merkle root")
    parser.add_argument("--round-id", type=int, required=True)
    parser.add_argument("--expected-root", default=None)
    parser.add_argument("--hashes", nargs="+", default=None, help="Accepted update hashes")
    parser.add_argument("--api-url", default=None, help="API base URL (e.g. http://localhost:8000)")
    parser.add_argument("--federation-id", default="fed-default", help="Federation ID")
    parser.add_argument("--api-key", default=None, help="API read/admin key (defaults to API_READ_KEY or API_ADMIN_KEY)")
    parser.add_argument("--ipfs-gateway", default=os.getenv("IPFS_GATEWAY_URL", "http://localhost:8080/ipfs"), help="IPFS gateway base URL")
    parser.add_argument("--rpc-url", default=None, help="Optional Ethereum RPC URL for on-chain check")
    parser.add_argument(
        "--round-registry-address",
        default=None,
        help="Optional TrainingRoundRegistry address for on-chain check",
    )
    parser.add_argument(
        "--require-coordinator-signature",
        action="store_true",
        help="Verify the coordinator Ed25519 signature over the canonical round commitment",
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

    api_key = args.api_key or os.getenv("API_READ_KEY") or os.getenv("API_ADMIN_KEY")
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

    persisted_leaves = rnd_data.get("merkle_leaves")
    try:
        art_resp = _fetch_json(f"{base}/rounds/{full_round_id}/artifacts", api_key)
    except RuntimeError as exc:
        print(f"FAIL round={full_round_id}: {exc}", file=sys.stderr)
        return 1
    artifacts = art_resp.get("data") or []
    if not artifacts:
        print(f"FAIL round={full_round_id}: no accepted artifacts found", file=sys.stderr)
        return 1

    verified_hashes: list[str] = []
    for art in artifacts:
        uid = art.get("update_id") or art.get("client_id") or "unknown"
        try:
            expected_hash = normalize_artifact_hash(art.get("artifact_hash"))
        except ValueError as exc:
            print(f"FAIL round={full_round_id}: update {uid} {exc}", file=sys.stderr)
            return 1
        uri = art.get("storage_uri")
        cid = art.get("ipfs_cid")
        if uri and str(uri).startswith("ipfs://"):  # resolve through the gateway, not as a local path
            cid = cid or str(uri)[len("ipfs://") :]
            uri = None
        fetch_url = uri if uri else (f"{args.ipfs_gateway.rstrip('/')}/{cid}" if cid else None)
        if not fetch_url:
            print(f"FAIL round={full_round_id}: update {uid} has no storage_uri or ipfs_cid", file=sys.stderr)
            return 1
        try:
            raw = _fetch_bytes(fetch_url, api_key if fetch_url.startswith(base) else None)
        except Exception as exc:
            print(f"FAIL round={full_round_id}: update {uid} artifact fetch failed: {exc}", file=sys.stderr)
            return 1
        actual_hash = hashlib.sha256(raw).hexdigest().lower()
        if actual_hash != expected_hash:
            print(
                f"FAIL round={full_round_id}: update {uid} artifact tampered (sha256 {actual_hash} != {expected_hash})",
                file=sys.stderr,
            )
            return 1
        verified_hashes.append(actual_hash)

    leaves = list(persisted_leaves) if persisted_leaves is not None else sorted(verified_hashes)
    # Rounds finalized before leaf normalization hold "sha256:<hex>" leaves; compare by digest.
    # The tree itself is rebuilt from the leaves exactly as stored.
    try:
        persisted_digests = sorted(normalize_artifact_hash(x) for x in (persisted_leaves or []))
    except ValueError:
        persisted_digests = None
    if persisted_leaves is not None and persisted_digests != sorted(verified_hashes):
        print(
            f"FAIL round={full_round_id}: persisted merkle_leaves do not match verified artifact hashes",
            file=sys.stderr,
        )
        return 1

    tree = MerkleTree(leaves)
    if tree.root_hex != stored_root:
        print(
            f"FAIL round={full_round_id}: computed {tree.root_hex} != stored {stored_root}",
            file=sys.stderr,
        )
        return 1
    if args.rpc_url and args.round_registry_address:
        try:
            on_chain_hex = _eth_call_get_round_merkle_root(
                args.rpc_url, args.round_registry_address, args.round_id
            )
        except RuntimeError as exc:
            print(f"FAIL round={full_round_id}: {exc}", file=sys.stderr)
            return 1
        if on_chain_hex != stored_root:
            print(
                f"FAIL round={full_round_id}: on-chain {on_chain_hex} != stored {stored_root}",
                file=sys.stderr,
            )
            return 1
    if args.require_coordinator_signature:
        import base64

        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        except ImportError:
            print(
                f"FAIL round={full_round_id}: cryptography package is required for --require-coordinator-signature",
                file=sys.stderr,
            )
            return 1
        sig_b64 = rnd_data.get("coordinator_signature")
        pub_b64 = rnd_data.get("coordinator_public_key")
        model_hash = str(rnd_data.get("model_version") or "")
        if not sig_b64 or not pub_b64:
            print(
                f"FAIL round={full_round_id}: missing coordinator_signature or coordinator_public_key",
                file=sys.stderr,
            )
            return 1
        commitment = build_round_commitment_bytes(
            args.federation_id, args.round_id, stored_root, model_hash
        )
        try:
            pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64))
            pub.verify(base64.b64decode(sig_b64), commitment)
        except (InvalidSignature, ValueError) as exc:
            print(
                f"FAIL round={full_round_id}: invalid coordinator signature: {exc}",
                file=sys.stderr,
            )
            return 1
    print(f"OK round={full_round_id}: root={tree.root_hex} ({len(leaves)} updates)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
