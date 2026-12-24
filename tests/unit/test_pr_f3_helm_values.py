from __future__ import annotations

from pathlib import Path

import yaml


def test_helm_values_define_backup_postgres_monitoring_and_pull_policy():
    values = yaml.safe_load(Path("deploy/helm/trustfl/values.yaml").read_text(encoding="utf-8"))
    assert values["api"]["image"]["pullPolicy"] == "IfNotPresent"
    assert values["postgres"]["image"].startswith("postgres:15")
    assert values["backup"]["enabled"] is True
    assert values["backup"]["retentionDays"] >= 1
    assert values["backup"]["storageSize"]
    assert values["backup"]["schedule"]
    assert "enabled" in values["monitoring"]


def test_backup_cronjob_uses_zkp_artifacts_claim_name():
    text = Path("deploy/helm/trustfl/templates/backup-cronjob.yaml").read_text(encoding="utf-8")
    assert "coordinator.zkpArtifactsClaim" in text
    assert "-zkp-artifacts" in text
    assert 'claimName: {{ include "trustfl.fullname" . }}-zkp\n' not in text
