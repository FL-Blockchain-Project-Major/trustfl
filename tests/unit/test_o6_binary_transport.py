import numpy as np
import pytest

from packages.crypto.trustfl_crypto.binary_transport import (
    StreamingFedAvgAccumulator,
    decode_npz_update,
    encode_npz_update,
)


def test_npz_roundtrip_and_sha256_verification():
    params = [np.array([[1.0, 2.0], [3.0, 4.0]], dtype=np.float32)]
    raw, digest = encode_npz_update(params)
    decoded = decode_npz_update(raw, expected_sha256=digest)
    assert len(decoded) == 1
    assert np.allclose(decoded[0], params[0])

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        decode_npz_update(raw, expected_sha256="00" * 32)


def test_streaming_fedavg_accumulator_matches_weighted_average():
    acc = StreamingFedAvgAccumulator()
    acc.add([[1.0, 2.0]], num_examples=10)
    acc.add([[4.0, 5.0]], num_examples=20)
    result = acc.finalize()
    assert np.allclose(result[0], [3.0, 4.0])
