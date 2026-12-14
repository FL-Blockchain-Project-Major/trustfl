import pytest

from packages.crypto.trustfl_crypto.canonical import canonical_artifact_bytes


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf")])
def test_canonical_json_rejects_nan_and_inf(bad_val):
    with pytest.raises(ValueError):
        canonical_artifact_bytes([[bad_val]], 10, {"loss": 0.5})


def test_canonical_json_cross_language_vector():
    raw = canonical_artifact_bytes([[1, 3.5]], 10, {"loss": 0.5})
    assert raw == b'{"metrics":{"loss":0.5},"num_examples":10,"parameters":[[1.0,3.5]]}'
