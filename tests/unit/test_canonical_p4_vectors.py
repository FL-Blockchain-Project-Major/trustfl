import pytest

from packages.crypto.trustfl_crypto.canonical import canonical_json_bytes


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf")])
def test_canonical_json_rejects_nan_and_inf(bad_val):
    with pytest.raises(ValueError):
        canonical_json_bytes({"w": [bad_val]})


def test_canonical_json_cross_language_vector():
    obj = {"b": 2, "a": [1, 3.5, "ok"]}
    assert canonical_json_bytes(obj) == b'{"a":[1,3.5,"ok"],"b":2}'
