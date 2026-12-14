import numpy as np
import pytest

from packages.crypto.trustfl_crypto.dp import DPConfig, GaussianAccountant, apply_client_dp


def test_client_dp_clips_adds_noise_and_enforces_budget():
    cfg = DPConfig(enabled=True, clip_norm=1.0, noise_multiplier=1.1, epsilon_budget=9.0, seed=42)
    accountant = GaussianAccountant(epsilon_budget=cfg.epsilon_budget, delta=cfg.delta)

    noisy = apply_client_dp([[10.0, 0.0]], [[0.0, 0.0]], cfg, accountant=accountant)
    assert accountant.rounds_accounted == 1
    assert accountant.epsilon_spent > 0
    assert not np.allclose(noisy[0], [1.0, 0.0])

    # Second step fits within 9.0, third should exhaust budget
    apply_client_dp([[10.0, 0.0]], [[0.0, 0.0]], cfg, accountant=accountant)
    with pytest.raises(RuntimeError, match="budget exhausted"):
        apply_client_dp([[10.0, 0.0]], [[0.0, 0.0]], cfg, accountant=accountant)
