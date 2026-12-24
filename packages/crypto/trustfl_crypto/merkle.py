from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

_HEX64 = re.compile(r"[0-9a-f]{64}")


def normalize_artifact_hash(value: object) -> str:
    """Return the bare lowercase 64-hex SHA-256 digest for an artifact hash.

    Stored artifact hashes are written as ``sha256:<hex>`` (see
    ``compute_sha256``); bare hex is also accepted. Anything else is rejected,
    so a Merkle leaf can never be an update id, client id or placeholder.
    """
    text = str(value or "").strip().lower().removeprefix("sha256:")
    if not _HEX64.fullmatch(text):
        raise ValueError("artifact hash must be a SHA-256 digest ('sha256:<64 hex>' or 64 hex)")
    return text


def build_round_commitment_bytes(
    federation_id: str,
    round_number: int,
    merkle_root: str,
    output_model_hash: str,
) -> bytes:
    """Canonical bytes signed by the coordinator for a finalized round commitment."""
    norm_root = normalize_artifact_hash(merkle_root) if merkle_root else ""
    try:
        norm_model = normalize_artifact_hash(output_model_hash)
    except ValueError:
        norm_model = str(output_model_hash)
    return (
        b"trustfl-round-commitment-v1"
        + f"|{federation_id}|{int(round_number)}|{norm_root}|{norm_model}".encode("utf-8")
    )


def _hash_leaf(data: bytes) -> bytes:
    return hashlib.sha256(b"\x00" + data).digest()


def _hash_node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


@dataclass(frozen=True)
class MerkleProofStep:
    sibling_hex: str
    is_left: bool


class MerkleTree:
    """Domain-separated SHA-256 Merkle tree over deterministically sorted update hashes.

    Leaf hashes use prefix ``0x00`` and internal nodes use prefix ``0x01`` to prevent
    second-preimage attacks. Odd nodes at any level are promoted unchanged to the next
    level (no duplication).
    """

    def __init__(self, items: list[bytes | str]) -> None:
        if not items:
            raise ValueError("Cannot build MerkleTree from empty item list")
        normalized = sorted(
            item.encode("utf-8") if isinstance(item, str) else item for item in items
        )
        self._items = normalized
        self._levels: list[list[bytes]] = [[_hash_leaf(x) for x in normalized]]
        while len(self._levels[-1]) > 1:
            cur = self._levels[-1]
            nxt: list[bytes] = []
            for i in range(0, len(cur), 2):
                if i + 1 < len(cur):
                    nxt.append(_hash_node(cur[i], cur[i + 1]))
                else:
                    nxt.append(cur[i])
            self._levels.append(nxt)

    @property
    def root_hex(self) -> str:
        return self._levels[-1][0].hex()

    @property
    def leaves(self) -> tuple[bytes, ...]:
        return tuple(self._items)

    def get_proof_by_index(self, idx: int) -> list[MerkleProofStep]:
        if idx < 0 or idx >= len(self._items):
            raise IndexError(f"Leaf index {idx} out of range for {len(self._items)} leaves")
        proof: list[MerkleProofStep] = []
        for level in self._levels[:-1]:
            is_right_node = idx % 2 == 1
            sibling_idx = idx - 1 if is_right_node else idx + 1
            if sibling_idx < len(level):
                proof.append(
                    MerkleProofStep(
                        sibling_hex=level[sibling_idx].hex(),
                        is_left=is_right_node,
                    )
                )
            idx //= 2
        return proof

    def get_proof(self, item: bytes | str) -> list[MerkleProofStep]:
        raw = item.encode("utf-8") if isinstance(item, str) else item
        idx = self._items.index(raw)
        return self.get_proof_by_index(idx)

    @staticmethod
    def verify_proof(item: bytes | str, proof: list[MerkleProofStep], root_hex: str) -> bool:
        raw = item.encode("utf-8") if isinstance(item, str) else item
        cur = _hash_leaf(raw)
        for step in proof:
            sib = bytes.fromhex(step.sibling_hex)
            cur = _hash_node(sib, cur) if step.is_left else _hash_node(cur, sib)
        return cur.hex() == root_hex
