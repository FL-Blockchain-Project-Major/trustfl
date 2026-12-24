from __future__ import annotations

from pathlib import Path

import pytest

from packages.crypto.trustfl_crypto.key_signer import build_signer_from_env


def test_build_signer_from_env_refuses_file_in_production(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("VAULT_ADDR", raising=False)
    monkeypatch.delenv("VAULT_TOKEN", raising=False)
    monkeypatch.delenv("TRUSTFL_ALLOW_FILE_KEYS", raising=False)
    with pytest.raises(RuntimeError, match="Refusing plain file signer backend"):
        build_signer_from_env(tmp_path / "key.enc")

    monkeypatch.setenv("TRUSTFL_ALLOW_FILE_KEYS", "true")
    signer = build_signer_from_env(tmp_path / "key.enc")
    assert signer is not None


# --- eval gate, through the real CoordinatorState entry point -------------------------------


def _digest(tag: str) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(tag.encode()).hexdigest()


def _state(monkeypatch, val_losses: list[float | None]):
    from apps.coordinator.network.server import CoordinatorState

    monkeypatch.setenv("ZKP_VERIFY_COMMAND", "true")
    state = CoordinatorState(min_clients=2, num_rounds=3, require_signatures=False)
    state.current_round = 1
    state._round_active = True
    for i, loss in enumerate(val_losses, start=1):
        cid = f"c{i}"
        state.registered_clients[cid] = {"pubkey": "k", "lifecycle": "ACTIVE"}
        metrics = {"loss": 0.5} if loss is None else {"loss": 0.5, "val_loss": loss}
        state.pending_updates[cid] = {
            "client_id": cid,
            "update_id": f"u{i}",
            "artifact_hash": _digest(f"u{i}"),
            "parameters": [[float(i), float(i)]],
            "num_examples": 10,
            "metrics": metrics,
        }
    return state


def test_degraded_aggregate_is_rejected_and_the_round_does_not_hang(monkeypatch):
    state = _state(monkeypatch, [2.0, 2.0])
    state._last_eval_loss = 1.0  # previous round's median
    before = list(state.global_parameters)

    state._aggregate_round(timed_out=False)

    assert state.round_history[-1]["status"] == "FAILED"
    assert state.round_history[-1]["reason"] == "eval_gate_rejected"
    assert state.current_round == 2  # the federation moved on instead of waiting forever
    assert state.pending_updates == {}
    assert state.global_parameters == before  # the rejected aggregate was not published
    assert state._last_eval_loss == 1.0  # baseline is not overwritten by a rejected round


def test_aggregate_within_threshold_is_accepted_and_updates_the_baseline(monkeypatch):
    state = _state(monkeypatch, [1.1, 1.1])
    state._last_eval_loss = 1.0

    state._aggregate_round(timed_out=False)

    assert state.current_round == 2
    assert state.round_history[-1].get("reason") != "eval_gate_rejected"
    assert state._last_eval_loss == 1.1


def test_gate_does_not_block_when_clients_report_no_val_loss(monkeypatch):
    state = _state(monkeypatch, [None, None])
    state._last_eval_loss = 1.0

    state._aggregate_round(timed_out=False)

    assert state.round_history[-1].get("reason") != "eval_gate_rejected"
    assert state.current_round == 2


def test_threshold_is_configurable(monkeypatch):
    monkeypatch.setenv("TRUSTFL_EVAL_GATE_MAX_DEGRADATION", "2.0")
    state = _state(monkeypatch, [2.0, 2.0])
    state._last_eval_loss = 1.0

    state._aggregate_round(timed_out=False)

    assert state.round_history[-1].get("reason") != "eval_gate_rejected"
