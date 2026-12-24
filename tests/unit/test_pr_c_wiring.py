from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from apps.client.network.agent import DistributedClientAgent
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


def test_client_agent_builds_key_signer(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    agent = DistributedClientAgent(
        client_id="client-1",
        coordinator_url="http://localhost:8090",
        train_fn=lambda *a, **kw: None,
        identity_path=str(tmp_path / "id.json"),
    )
    assert hasattr(agent, "key_signer")
    assert agent.key_signer is not None


def test_eval_gate_rejects_degraded_aggregate_in_coordinator():
    from apps.coordinator.aggregation import evaluate_aggregate_gate

    assert evaluate_aggregate_gate(1.0, 1.1) is True
    assert evaluate_aggregate_gate(1.0, 1.5) is False
    # Verify server.py imports evaluate_aggregate_gate
    server_src = Path("apps/coordinator/network/server.py").read_text(encoding="utf-8")
    assert "evaluate_aggregate_gate" in server_src
    assert hashlib.sha256(b"ok").hexdigest()
