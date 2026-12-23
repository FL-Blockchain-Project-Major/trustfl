from __future__ import annotations

import os

os.environ.setdefault("ENVIRONMENT", "development")


from apps.coordinator.aggregation import evaluate_aggregate_gate


def test_held_out_eval_gate_rejects_degraded_aggregate():
    assert evaluate_aggregate_gate(baseline_loss=1.0, candidate_loss=0.95, max_degradation=0.1) is True
    assert evaluate_aggregate_gate(baseline_loss=1.0, candidate_loss=1.25, max_degradation=0.1) is False
