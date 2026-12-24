from __future__ import annotations

from pathlib import Path

import yaml


def test_helm_backup_cronjob_claim_names_match_pvcs():
    cronjob_src = Path("deploy/helm/trustfl/templates/backup-cronjob.yaml").read_text(
        encoding="utf-8"
    )
    backup_pvc_src = Path("deploy/helm/trustfl/templates/backup-pvc.yaml").read_text(
        encoding="utf-8"
    )
    zkp_pvc_src = Path("deploy/helm/trustfl/templates/pvc-zkp.yaml").read_text(encoding="utf-8")
    values = yaml.safe_load(Path("deploy/helm/trustfl/values.yaml").read_text(encoding="utf-8"))

    assert "-backups" in cronjob_src and "-backups" in backup_pvc_src
    assert "zkpArtifactsClaim" in cronjob_src
    assert values["coordinator"]["zkpArtifactsClaim"] == "trustfl-zkp-artifacts"
    assert "zkpArtifactsClaim" in zkp_pvc_src or "zkp-artifacts" in zkp_pvc_src


def test_client_agent_stop_sets_event_cleanly(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    from apps.client.network.agent import DistributedClientAgent

    agent = DistributedClientAgent(
        client_id="client-stop",
        coordinator_url="http://127.0.0.1:59997",
        train_fn=lambda *_a, **_kw: None,
        identity_path=str(tmp_path / "id.json"),
    )
    agent.stop()
    assert agent._stop_event.is_set()
