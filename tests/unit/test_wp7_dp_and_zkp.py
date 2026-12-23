from __future__ import annotations

import os

os.environ.setdefault("ENVIRONMENT", "development")

import pytest

from packages.crypto.trustfl_crypto.dp import DPConfig, GaussianAccountant, apply_client_dp


def test_dp_accountant_persists_across_restarts_and_stops_on_exhaustion(tmp_path):
    state_path = tmp_path / "dp_accountant.json"
    cfg = DPConfig(enabled=True, clip_norm=1.0, noise_multiplier=1.1, epsilon_budget=8.0, seed=7)

    acc1 = GaussianAccountant.load(state_path, epsilon_budget=cfg.epsilon_budget, delta=cfg.delta)
    out1 = apply_client_dp([[10.0, 0.0]], [[0.0, 0.0]], cfg, accountant=acc1)
    acc1.save(state_path)
    assert acc1.rounds_accounted == 1
    assert acc1.epsilon_spent > 0
    # Clipped to norm 1.0 + noise (not 10.0)
    assert abs(out1[0][0]) < 8.0

    # Reload from disk (simulating client restart)
    acc2 = GaussianAccountant.load(state_path, epsilon_budget=cfg.epsilon_budget, delta=cfg.delta)
    assert acc2.rounds_accounted == 1
    assert acc2.epsilon_spent == pytest.approx(acc1.epsilon_spent)

    # Next spend exceeds budget=8.0 (step ~4.38 -> 8.76 > 8.0) -> stops training
    with pytest.raises(RuntimeError, match="DP privacy budget exhausted"):
        apply_client_dp([[1.0, 0.0]], [[0.0, 0.0]], cfg, accountant=acc2)
