from __future__ import annotations

import hashlib
import io
from typing import Any

import numpy as np


def encode_npz_update(parameters: list[Any]) -> tuple[bytes, str]:
    """Encode layer parameters as compressed .npz bytes and return (bytes, sha256_hex)."""
    buf = io.BytesIO()
    arrays = {f"layer_{i}": np.asarray(layer, dtype=np.float32) for i, layer in enumerate(parameters)}
    np.savez_compressed(buf, **arrays)
    raw = buf.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


def decode_npz_update(payload: bytes, expected_sha256: str | None = None) -> list[np.ndarray]:
    """Decode compressed .npz bytes (allow_pickle=False) and verify SHA-256 if provided."""
    if expected_sha256 is not None:
        actual = hashlib.sha256(payload).hexdigest()
        if actual.lower() != expected_sha256.strip().lower():
            raise ValueError(f"Binary update SHA-256 mismatch: expected {expected_sha256}, got {actual}")

    with np.load(io.BytesIO(payload), allow_pickle=False) as data:
        keys = sorted(data.files, key=lambda k: int(k.split("_", 1)[1]))
        return [data[k] for k in keys]


class StreamingFedAvgAccumulator:
    """Incremental weighted FedAvg accumulator that avoids holding all updates in memory."""

    def __init__(self) -> None:
        self._sums: list[np.ndarray] | None = None
        self._total_weight: int = 0
        self.count: int = 0

    def add(self, parameters: list[Any], num_examples: int = 1) -> None:
        weight = max(1, int(num_examples))
        arrays = [np.asarray(layer, dtype=np.float64) for layer in parameters]
        if self._sums is None:
            self._sums = [arr * weight for arr in arrays]
        else:
            if len(arrays) != len(self._sums):
                raise ValueError("Layer count mismatch in StreamingFedAvgAccumulator")
            for i, arr in enumerate(arrays):
                if arr.shape != self._sums[i].shape:
                    raise ValueError(f"Layer {i} shape mismatch: {arr.shape} != {self._sums[i].shape}")
                self._sums[i] += arr * weight
        self._total_weight += weight
        self.count += 1

    def finalize(self) -> list[list[float]]:
        if self._sums is None or self._total_weight <= 0:
            raise ValueError("No updates accumulated")
        return [(s / self._total_weight).tolist() for s in self._sums]
