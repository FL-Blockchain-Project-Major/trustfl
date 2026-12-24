from __future__ import annotations

import random
import time
from pathlib import Path

from apps.client.network.agent import DistributedClientAgent, backoff_delay


def test_backoff_delay_bounds_with_seeded_rng():
    rng = random.Random(42)
    for attempt in range(10):
        expected_cap = min(30.0, 1.0 * (2**attempt))
        val = backoff_delay(attempt, base=1.0, cap=30.0, rng=rng)
        assert 0.0 <= val <= expected_cap


def test_registration_deadline_exits_fast(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("FL_REGISTRATION_DEADLINE_SECONDS", "0.5")
    agent = DistributedClientAgent(
        client_id="client-deadline",
        coordinator_url="http://127.0.0.1:59998",
        train_fn=lambda *_a, **_kw: None,
        identity_path=str(tmp_path / "id.json"),
        max_retries=20,
        retry_delay=0.2,
    )
    agent.register = lambda: False  # type: ignore[method-assign]
    start = time.monotonic()
    agent.start_background_loop(wait_for_registration=True)
    elapsed = time.monotonic() - start
    assert agent.failed is True
    assert elapsed < 5.0
