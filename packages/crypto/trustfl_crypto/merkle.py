from __future__ import annotations

import hashlib
from dataclasses import dataclass


def _hash_leaf(data: bytes) -> bytes:
    return hashlib.sha256(b"\x00" + data).digest()


def _hash_node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


@dataclass(frozen=True)
class MerkleProofStep:
    sibling_hex: str
    is_left: bool


class MerkleTree:
    """Domain-separated SHA-256 Merkle tree over deterministically sorted update hashes."""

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

    def get_proof(self, item: bytes | str) -> list[MerkleProofStep]:
        raw = item.encode("utf-8") if isinstance(item, str) else item
        idx = self._items.index(raw)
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

    @staticmethod
    def verify_proof(item: bytes | str, proof: list[MerkleProofStep], root_hex: str) -> bool:
        raw = item.encode("utf-8") if isinstance(item, str) else item
        cur = _hash_leaf(raw)
        for step in proof:
            sib = bytes.fromhex(step.sibling_hex)
            cur = _hash_node(sib, cur) if step.is_left else _hash_node(cur, sib)
        return cur.hex() == root_hex
