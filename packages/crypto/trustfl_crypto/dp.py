from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(frozen=True)
class DPConfig:
    """Per-federation client-side differential privacy configuration."""

    enabled: bool = True
    clip_norm: float = 1.0
    noise_multiplier: float = 1.1
    epsilon_budget: float = 10.0
    delta: float = 1e-5
    seed: int | None = None


class GaussianAccountant:
    """Simple per-round privacy budget accountant for Gaussian mechanism."""

    def __init__(self, epsilon_budget: float, delta: float = 1e-5) -> None:
        if epsilon_budget <= 0:
            raise ValueError("epsilon_budget must be positive")
        self.epsilon_budget = float(epsilon_budget)
        self.delta = float(delta)
        self.epsilon_spent = 0.0
        self.rounds_accounted = 0

    def step_epsilon(self, noise_multiplier: float) -> float:
        if noise_multiplier <= 0:
            raise ValueError("noise_multiplier must be positive")
        return math.sqrt(2.0 * math.log(1.25 / self.delta)) / noise_multiplier

    def spend(self, noise_multiplier: float) -> float:
        step = self.step_epsilon(noise_multiplier)
        if self.epsilon_spent + step > self.epsilon_budget:
            raise RuntimeError(
                f"DP privacy budget exhausted: spent={self.epsilon_spent:.3f} + "
                f"step={step:.3f} > budget={self.epsilon_budget:.3f}"
            )
        self.epsilon_spent += step
        self.rounds_accounted += 1
        return self.epsilon_spent

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(
                {
                    "epsilon_budget": self.epsilon_budget,
                    "delta": self.delta,
                    "epsilon_spent": self.epsilon_spent,
                    "rounds_accounted": self.rounds_accounted,
                }
            ),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: str | Path, epsilon_budget: float, delta: float = 1e-5) -> GaussianAccountant:
        p = Path(path)
        acc = cls(epsilon_budget=epsilon_budget, delta=delta)
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            acc.epsilon_spent = float(data.get("epsilon_spent", 0.0))
            acc.rounds_accounted = int(data.get("rounds_accounted", 0))
        return acc


def apply_client_dp(
    parameters: list[Any],
    ref_parameters: list[Any] | None,
    config: DPConfig,
    accountant: GaussianAccountant | None = None,
) -> list[list[float]]:
    """Clip update delta to clip_norm and add calibrated Gaussian noise."""
    if not config.enabled:
        return [np.asarray(layer, dtype=np.float64).tolist() for layer in parameters]

    if accountant is not None:
        accountant.spend(config.noise_multiplier)

    arrays = [np.asarray(layer, dtype=np.float64) for layer in parameters]
    if ref_parameters is not None:
        refs = [np.asarray(r, dtype=np.float64) for r in ref_parameters]
        deltas = [a - r for a, r in zip(arrays, refs, strict=True)]
    else:
        refs = [np.zeros_like(a) for a in arrays]
        deltas = arrays

    sq_norm = sum(float(np.sum(d * d)) for d in deltas)
    norm = float(np.sqrt(sq_norm))
    if norm > config.clip_norm and norm > 0:
        scale = config.clip_norm / norm
        deltas = [d * scale for d in deltas]

    rng = np.random.default_rng(config.seed)
    sigma = config.noise_multiplier * config.clip_norm
    noisy = [r + d + rng.normal(0.0, sigma, size=d.shape) for r, d in zip(refs, deltas, strict=True)]
    return [layer.tolist() for layer in noisy]
