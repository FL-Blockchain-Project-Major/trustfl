from apps.coordinator.aggregation import aggregate_robust, clip_update_numpy


def test_clip_update_numpy_bounds_norm():
    clipped = clip_update_numpy([[3.0, 4.0]], [[0.0, 0.0]], max_norm=2.5)
    assert abs(clipped[0][0] - 1.5) < 1e-6
    assert abs(clipped[0][1] - 2.0) < 1e-6


def test_robust_aggregation_rules_resist_poisoned_outlier():
    updates = [
        {"parameters": [[1.0, 1.0]], "num_examples": 10},
        {"parameters": [[1.1, 0.9]], "num_examples": 10},
        {"parameters": [[0.9, 1.1]], "num_examples": 10},
        {"parameters": [[1000.0, 1000.0]], "num_examples": 10},
    ]
    med = aggregate_robust(updates, method="coordinate_median", clip_norm=0)
    assert abs(med[0][0] - 1.05) < 1e-6

    tmean = aggregate_robust(updates, method="trimmed_mean", clip_norm=0, trim_ratio=0.25)
    assert abs(tmean[0][0] - 1.05) < 1e-6

    krum = aggregate_robust(updates, method="krum", clip_norm=0, num_byzantine=1)
    assert krum[0][0] < 2.0
