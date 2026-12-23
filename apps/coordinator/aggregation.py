from __future__ import annotations

import os
from typing import Any

import numpy as np


def evaluate_aggregate_gate(
    baseline_loss: float | None,
    candidate_loss: float | None,
    max_degradation: float = 0.25,
) -> bool:
    """Held-out evaluation gate: reject an aggregate if loss degrades beyond max_degradation."""
    if baseline_loss is None or candidate_loss is None:
        return True
    return candidate_loss <= baseline_loss * (1.0 + max_degradation)


def clip_update_numpy(
    params: list[Any],
    ref_params: list[Any] | None,
    max_norm: float,
) -> list[list[float]]:
    """Clip update delta L2 norm using vectorized NumPy operations."""
    if max_norm <= 0:
        return [np.asarray(layer, dtype=np.float64).tolist() for layer in params]
    arrays = [np.asarray(layer, dtype=np.float64) for layer in params]
    if ref_params:
        refs = [np.asarray(r, dtype=np.float64) for r in ref_params]
        deltas = [a - r for a, r in zip(arrays, refs, strict=True)]
    else:
        refs = [np.zeros_like(a) for a in arrays]
        deltas = arrays

    sq_norm = sum(float(np.sum(d * d)) for d in deltas)
    norm = float(np.sqrt(sq_norm))
    if norm > max_norm and norm > 0:
        scale = max_norm / norm
        clipped = [r + d * scale for r, d in zip(refs, deltas, strict=True)]
    else:
        clipped = arrays
    return [c.tolist() for c in clipped]


def aggregate_robust(
    updates: list[dict[str, Any]],
    ref_params: list[Any] | None = None,
    method: str = "fedavg",
    clip_norm: float = 10.0,
    trim_ratio: float = 0.2,
    num_byzantine: int = 1,
) -> list[list[float]]:
    """Aggregate client updates with vectorized clipping and pluggable robust rule."""
    if not updates:
        raise ValueError("No updates to aggregate")

    clipped_params = [
        clip_update_numpy(u["parameters"], ref_params, clip_norm) for u in updates
    ]
    num_layers = len(clipped_params[0])
    rule = (method or "fedavg").strip().lower()

    if rule == "coordinate_median":
        return [
            np.median(np.stack([np.asarray(p[i], dtype=np.float64) for p in clipped_params], axis=0), axis=0).tolist()
            for i in range(num_layers)
        ]

    if rule == "trimmed_mean":
        n = len(clipped_params)
        k = int(n * trim_ratio)
        if 2 * k >= n:
            k = max(0, (n - 1) // 2)
        result = []
        for i in range(num_layers):
            stacked = np.sort(np.stack([np.asarray(p[i], dtype=np.float64) for p in clipped_params], axis=0), axis=0)
            trimmed = stacked[k : n - k] if k > 0 else stacked
            result.append(np.mean(trimmed, axis=0).tolist())
        return result

    if rule == "krum":
        n = len(clipped_params)
        f = min(num_byzantine, max(0, (n - 3) // 2))
        flat = [np.concatenate([np.asarray(layer, dtype=np.float64).ravel() for layer in p]) for p in clipped_params]
        scores = []
        for i in range(n):
            dists = sorted(float(np.sum((flat[i] - flat[j]) ** 2)) for j in range(n) if j != i)
            take = max(1, n - f - 2)
            scores.append((sum(dists[:take]), i))
        best_idx = min(scores, key=lambda x: x[0])[1]
        return clipped_params[best_idx]

    # Default: weighted FedAvg with MAX_CLIENT_WEIGHT_SHARE cap (default 0.5)
    raw_weights = np.array([max(1, int(u.get("num_examples", 1))) for u in updates], dtype=np.float64)
    total_w = float(np.sum(raw_weights))
    weights = raw_weights / total_w
    max_share = float(os.getenv("MAX_CLIENT_WEIGHT_SHARE", "0.5"))
    if len(updates) > 1 and 0 < max_share < 1.0:
        weights = np.minimum(weights, max_share)
        weights = weights / np.sum(weights)
    result = []
    for i in range(num_layers):
        stacked = np.stack([np.asarray(p[i], dtype=np.float64) for p in clipped_params], axis=0)
        view_shape = (len(updates),) + (1,) * (stacked.ndim - 1)
        result.append(np.sum(stacked * weights.reshape(view_shape), axis=0).tolist())
    return result
