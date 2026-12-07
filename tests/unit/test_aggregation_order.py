from trustfl_core.flower_app import (
    ClientApp,
    EvaluateIns,
    EvaluateRes,
    FedAvg,
    FitIns,
    FitRes,
    FlowerClient,
    ServerApp,
)
from trustfl_crypto.canonical import canonical_artifact_bytes

from apps.coordinator.network.server import _fedavg


def test_fedavg_independent_of_arrival_order():
    """Verify FedAvg aggregation produces identical global parameters regardless of arrival order."""
    # Create updates with slight float nuances and different client IDs
    u1 = {
        "client_id": "client-A",
        "parameters": [[0.10000000000000002, 0.20000000000000004], [0.3]],
        "num_examples": 100,
        "metrics": {"loss": 0.5},
    }
    u2 = {
        "client_id": "client-B",
        "parameters": [[0.10000000000000009, 0.2000000000000001], [0.30000000000000004]],
        "num_examples": 200,
        "metrics": {"loss": 0.4},
    }
    u3 = {
        "client_id": "client-C",
        "parameters": [[0.3, 0.4], [0.5]],
        "num_examples": 300,
        "metrics": {"loss": 0.3},
    }

    updates = [u1, u2, u3]

    # Compute aggregation with standard order
    res_base = _fedavg(updates)
    bytes_base = canonical_artifact_bytes(res_base, sum(u["num_examples"] for u in updates), {})

    # Test all permutations of arrival order
    orders = [
        [u1, u2, u3],
        [u3, u2, u1],
        [u2, u1, u3],
        [u2, u3, u1],
        [u1, u3, u2],
        [u3, u1, u2],
    ]

    for order in orders:
        res = _fedavg(order)
        order_ids = [u["client_id"] for u in order]
        assert res == res_base, f"FedAvg result differed for order: {order_ids}"
        bytes_order = canonical_artifact_bytes(res, sum(u["num_examples"] for u in updates), {})
        assert bytes_order == bytes_base, "Canonical artifact bytes differed across arrival orders"


def test_federated_rounds_propagate_sample_weighted_global_parameters():
    received_fit = {"client-a": [], "client-b": []}
    received_eval = {"client-a": [], "client-b": []}

    class UpdatingClient(FlowerClient):
        def __init__(self, client_id: str, increment: float, num_examples: int) -> None:
            self.client_id = client_id
            self.increment = increment
            self.num_examples = num_examples

        def fit(self, ins: FitIns) -> FitRes:
            received_fit[self.client_id].append(ins.parameters[0][0])
            return FitRes(
                parameters=[[ins.parameters[0][0] + self.increment]],
                num_examples=self.num_examples,
            )

        def evaluate(self, ins: EvaluateIns) -> EvaluateRes:
            received_eval[self.client_id].append(ins.parameters[0][0])
            return EvaluateRes(loss=None, num_examples=self.num_examples)

    clients = {
        "client-a": UpdatingClient("client-a", increment=1.0, num_examples=1),
        "client-b": UpdatingClient("client-b", increment=3.0, num_examples=3),
    }
    server = ServerApp(
        FedAvg(
            fraction_fit=1.0,
            fraction_evaluate=1.0,
            min_fit_clients=2,
            min_evaluate_clients=2,
            min_available_clients=2,
            initial_parameters=[[0.0]],
        ),
        num_rounds=2,
    )
    app = ClientApp(client_fn=clients.__getitem__)

    server.fit_round(1, app, list(clients))
    first_global = 2.5
    server.fit_round(2, app, list(clients))

    assert received_fit == {
        "client-a": [0.0, first_global],
        "client-b": [0.0, first_global],
    }
    assert received_eval == {
        "client-a": [first_global, 5.0],
        "client-b": [first_global, 5.0],
    }
    assert server.parameters == [[5.0]]
