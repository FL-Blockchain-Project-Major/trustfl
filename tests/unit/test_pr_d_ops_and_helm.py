from __future__ import annotations

from pathlib import Path


def test_alertmanager_has_no_unexpanded_env_vars():
    text = Path("deploy/monitoring/alertmanager.yml").read_text(encoding="utf-8")
    assert "${" not in text
    assert "url_file:" in text


def test_backup_cronjob_uses_pvc_not_emptydir():
    text = Path("deploy/helm/trustfl/templates/backup-cronjob.yaml").read_text(encoding="utf-8")
    assert "emptyDir" not in text
    assert "persistentVolumeClaim" in text
    assert "zkp" in text
    assert "ipfs" in text


def test_helm_deployments_have_anti_affinity_and_topology_spread():
    for name in ("deployment-api.yaml", "deployment-dashboard.yaml"):
        text = Path(f"deploy/helm/trustfl/templates/{name}").read_text(encoding="utf-8")
        assert "podAntiAffinity" in text
        assert "topologySpreadConstraints" in text


def test_prometheus_rules_include_coordinator_and_backup_alerts():
    text = Path("deploy/helm/trustfl/templates/prometheusrule.yaml").read_text(encoding="utf-8")
    for alert in (
        "TrustFLRoundStalled",
        "TrustFLLeaseLost",
        "TrustFLOutboxBacklog",
        "TrustFLTxFailures",
        "TrustFLRpcDown",
        "TrustFLBackupFailed",
    ):
        assert alert in text
