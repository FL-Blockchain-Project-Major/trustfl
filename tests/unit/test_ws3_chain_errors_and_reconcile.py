from __future__ import annotations

import logging

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.api.api.db.models import (
    Base,
    BlockchainOutbox,
    CoordinatorLease,
    Federation,
    Round,
    Update,
)
from apps.coordinator.network.server import CoordinatorState
from apps.coordinator.persistence import CoordinatorPersistence
from packages.blockchain.trustfl_blockchain.tx_policy import (
    PermanentChainError,
    classify_chain_error,
)


def _sqlite_persistence(tmp_path, federation_id: str = "fed-ws3") -> CoordinatorPersistence:
    engine = create_engine(f"sqlite:///{tmp_path / 'ws3.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    p = CoordinatorPersistence.__new__(CoordinatorPersistence)
    p.SessionLocal = session_local
    p.Client = __import__("apps.api.api.db.models", fromlist=["Client"]).Client
    p.Federation = Federation
    p.ModelArtifact = __import__("apps.api.api.db.models", fromlist=["ModelArtifact"]).ModelArtifact
    p.Round = Round
    p.Update = Update
    p.FederationStatus = __import__("apps.api.api.db.models", fromlist=["FederationStatus"]).FederationStatus
    p.RoundStatus = __import__("apps.api.api.db.models", fromlist=["RoundStatus"]).RoundStatus
    p.UpdateStatus = __import__("apps.api.api.db.models", fromlist=["UpdateStatus"]).UpdateStatus
    p.BlockchainOutbox = BlockchainOutbox
    p.ClientLifecycleStatus = __import__(
        "apps.api.api.db.models", fromlist=["ClientLifecycleStatus"]
    ).ClientLifecycleStatus
    p.CoordinatorLease = CoordinatorLease
    p.AuthorizationNonce = __import__(
        "apps.api.api.db.models", fromlist=["AuthorizationNonce"]
    ).AuthorizationNonce
    p.federation_id = federation_id
    p.holder_id = "coord-ws3"
    p.ensure_federation(min_clients=1, max_rounds=3)
    assert p.acquire_lease(ttl_seconds=60)
    return p


class _MockChain:
    def __init__(self, *, round_statuses: dict[int, int] | None = None):
        self.round_statuses = dict(round_statuses or {1: 2})
        self.last_error: str | None = None
        self.last_error_permanent: bool = False
        self.submit_calls = 0
        self.activate_calls: list[int] = []
        self.submit_behavior = "ok"
        self.transient_failures_left = 0

    def get_round_status(self, round_id: int) -> int:
        if round_id == -1:
            raise ConnectionError("rpc unavailable")
        return self.round_statuses.get(round_id, 0)

    def register_client(self, *_args) -> bool:
        return True

    def create_round(self, round_id: int, _version: str) -> bool:
        self.round_statuses[round_id] = 1
        return True

    def activate_round(self, round_id: int) -> bool:
        self.activate_calls.append(round_id)
        self.round_statuses[round_id] = 2
        return True

    def submit_update(self, *_args) -> bool:
        self.submit_calls += 1
        if self.submit_behavior == "revert":
            self.last_error = "execution reverted: UpdateRegistry: stale or invalid round"
            self.last_error_permanent = True
            return False
        if self.submit_behavior == "transient" and self.transient_failures_left > 0:
            self.transient_failures_left -= 1
            self.last_error = "nonce too low"
            self.last_error_permanent = False
            raise OSError("nonce too low")
        self.last_error = None
        self.last_error_permanent = False
        return True

    def mark_verification_state(self, *_args) -> bool:
        return True

    def record_aggregation(self, *_args) -> bool:
        return True

    def finalize_round(self, *_args) -> bool:
        return True


def test_classify_chain_error_separates_permanent_and_transient():
    assert classify_chain_error("execution reverted: UpdateRegistry: stale or invalid round") == "permanent"
    assert classify_chain_error("reverted with reason string 'bad state'") == "permanent"
    assert classify_chain_error("connection refused") == "transient"
    assert classify_chain_error("nonce too low") == "transient"
    assert classify_chain_error("replacement transaction underpriced") == "transient"
    assert classify_chain_error("503 Service Unavailable") == "transient"
    assert classify_chain_error("429 Too Many Requests / rate limit") == "transient"
    assert classify_chain_error("header not found (possible reorg)") == "transient"


def test_revert_storm_stops_after_one_retry_marks_outbox_failed_and_raises_counter(
    monkeypatch, tmp_path, caplog
):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("FL_CHAIN_CALL_RETRY_BASE_SECONDS", "0")
    monkeypatch.setattr("apps.coordinator.network.server.CHAIN_CALL_RETRY_BASE_SECONDS", 0.0)
    persistence = _sqlite_persistence(tmp_path)
    chain = _MockChain(round_statuses={1: 2})
    chain.submit_behavior = "revert"
    state = CoordinatorState(
        min_clients=1,
        num_rounds=2,
        blockchain_client=chain,
        persistence=persistence,
        require_signatures=False,
        require_zkp=False,
    )
    assert state.register_client("client_001", {})
    with caplog.at_level(logging.ERROR):
        ok = state.submit_update("client_001", 1, [[1.0]], 1, {"loss": 0.1})
    assert ok is False
    assert chain.submit_calls == 2  # initial attempt + 1 retry only
    assert state._chain_permanent_failures.get("submitUpdate") == 1
    assert any("Permanent blockchain failure in submitUpdate" in rec.message for rec in caplog.records)

    with persistence._session() as db:
        outbox = db.get(BlockchainOutbox, "outbox_update_update_client_001_1")
        assert outbox is not None
        assert outbox.status == "FAILED"
        assert "stale or invalid round" in (outbox.last_error or "")
        # Update stays SUBMITTED (not rolled back or falsely REJECTED) so operators can tell "given up".
        upd = db.get(Update, "update_client_001_1")
        assert upd is not None
        assert upd.status.value == "SUBMITTED"

    # Outbox worker must not automatically retry the FAILED event.
    state._process_blockchain_outbox()
    assert chain.submit_calls == 2


def test_transient_error_still_retries_with_backoff_and_succeeds(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr("apps.coordinator.network.server.CHAIN_CALL_RETRY_BASE_SECONDS", 0.0)
    persistence = _sqlite_persistence(tmp_path)
    chain = _MockChain(round_statuses={1: 2})
    chain.submit_behavior = "transient"
    chain.transient_failures_left = 2
    state = CoordinatorState(
        min_clients=1,
        num_rounds=2,
        blockchain_client=chain,
        persistence=persistence,
        require_signatures=False,
        require_zkp=False,
    )
    assert state.register_client("client_001", {})
    assert state.submit_update("client_001", 1, [[1.0]], 1, {"loss": 0.1}) is True
    assert chain.submit_calls == 3
    assert state._chain_permanent_failures == {}


def test_startup_reconcile_missing_round_fails_fast_chaos(monkeypatch, tmp_path):
    """Reproduce fact 2: DB says round 2 is COLLECTING, reset chain reports round 2 = None."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("COORDINATOR_CHAIN_RECONCILE", raising=False)
    persistence = _sqlite_persistence(tmp_path)
    persistence.start_round(2, "v2")
    reset_chain = _MockChain(round_statuses={})  # fresh empty chain after redeploy

    with pytest.raises(RuntimeError, match="the chain does not know round 2"):
        CoordinatorState(
            min_clients=1,
            num_rounds=3,
            blockchain_client=reset_chain,
            persistence=persistence,
            require_signatures=False,
            require_zkp=False,
        )


def test_startup_reconcile_activates_created_round_and_accepts_active(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    persistence = _sqlite_persistence(tmp_path)
    persistence.start_round(2, "v2")

    created_chain = _MockChain(round_statuses={2: 1})
    CoordinatorState(
        min_clients=1,
        num_rounds=3,
        blockchain_client=created_chain,
        persistence=persistence,
        require_signatures=False,
        require_zkp=False,
    )
    assert created_chain.activate_calls == [2]

    active_chain = _MockChain(round_statuses={2: 2})
    CoordinatorState(
        min_clients=1,
        num_rounds=3,
        blockchain_client=active_chain,
        persistence=persistence,
        require_signatures=False,
        require_zkp=False,
    )
    assert active_chain.activate_calls == []


def test_startup_reconcile_finalized_on_chain_while_collecting_fails_fast(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    persistence = _sqlite_persistence(tmp_path)
    persistence.start_round(2, "v2")
    ahead_chain = _MockChain(round_statuses={2: 3})

    with pytest.raises(RuntimeError, match="already Finalized on-chain"):
        CoordinatorState(
            min_clients=1,
            num_rounds=3,
            blockchain_client=ahead_chain,
            persistence=persistence,
            require_signatures=False,
            require_zkp=False,
        )

    # warn and off modes allow startup to continue
    monkeypatch.setenv("COORDINATOR_CHAIN_RECONCILE", "warn")
    CoordinatorState(
        min_clients=1,
        num_rounds=3,
        blockchain_client=ahead_chain,
        persistence=persistence,
        require_signatures=False,
        require_zkp=False,
    )
    monkeypatch.setenv("COORDINATOR_CHAIN_RECONCILE", "off")
    CoordinatorState(
        min_clients=1,
        num_rounds=3,
        blockchain_client=ahead_chain,
        persistence=persistence,
        require_signatures=False,
        require_zkp=False,
    )


def test_process_blockchain_outbox_marks_permanent_error_failed():
    p_mock = CoordinatorPersistence.__new__(CoordinatorPersistence)
    failed_events = []

    p_mock.claim_blockchain_events = lambda _limit: [
        {"id": "e1", "event_type": "UPDATE_SUBMISSION", "payload": {}, "attempts": 1}
    ]
    p_mock.mark_blockchain_failed = lambda eid, err: failed_events.append((eid, err))
    p_mock.mark_blockchain_retry = lambda eid, err: (_ for _ in ()).throw(
        AssertionError(f"must not retry permanent error: {eid} {err}")
    )

    def _handler(_t, _p):
        raise PermanentChainError("execution reverted")

    p_mock.process_blockchain_outbox(_handler)
    assert failed_events == [("e1", "execution reverted")]
