from packages.observability.trustfl_observability.metrics import MetricsRegistry


def test_metrics_observe_is_bounded_and_emits_type_help():
    reg = MetricsRegistry()
    for i in range(1500):
        reg.observe("req_latency", float(i))
    _, (_, _, window) = next(iter(reg._histograms.items()))
    assert len(window) == 1000
    rendered = reg.render()
    assert "# TYPE req_latency summary" in rendered
    assert "# HELP req_latency" in rendered
    assert "req_latency_count 1500" in rendered
