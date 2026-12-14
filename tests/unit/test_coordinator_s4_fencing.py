from unittest.mock import MagicMock

import pytest

from apps.coordinator.network.server import CoordinatorState


def test_restore_state_failure_raises_instead_of_serving_partial_state(monkeypatch):
    monkeypatch.setenv("ZKP_VERIFY_COMMAND", "true")
    persistence = MagicMock()
    persistence.restore_state.side_effect = RuntimeError("db connection lost")
    with pytest.raises(RuntimeError, match="db connection lost"):
        CoordinatorState(
            min_clients=1,
            num_rounds=1,
            require_signatures=False,
            persistence=persistence,
        )
