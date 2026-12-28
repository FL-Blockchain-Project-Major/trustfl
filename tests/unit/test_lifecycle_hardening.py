"""Regression tests for update/round lifecycle ordering, retries, and multi-round recovery."""

from __future__ import annotations

import json
import threading
import time
import uuid
from unittest.mock import MagicMock, patch

import pytest
import requests
from trustfl_crypto.canonical import hash_parameters
from trustfl_crypto.keys import ClientIdentity
from trustfl_crypto.signer import UpdateSigner
from trustfl_storage.client import IPFSStorageClient, compute_sha256

from apps.api.api.db.models import Base, Round, RoundStatus, Update, UpdateStatus
from apps.api.api.db.session import SessionLocal, engine
from apps.client.network.agent import DistributedClientAgent
from apps.coordinator.network import server
from apps.coordinator.network.server import CoordinatorServer, CoordinatorState
from apps.coordinator.persistence import CoordinatorPersistence
from packages.blockchain.trustfl_blockchain.client import BlockchainClient
from tests.persistence_helpers import acquire_test_lease
from tests.request_auth_helpers import signed_headers


@pytest.fixture()
def fresh_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


class _StrictContractChain:
    """In-memory chain enforcing UpdateRegistry & TrainingRoundRegistry state machine."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.clients: set[str] = set()
        self.rounds: dict[int, str] = {}  # round_id -> CREATED|ACTIVE|FINALIZED
        self.updates: dict[str, str] = {}  # update_id -> SUBMITTED|VERIFIED|AGGREGATED|REJECTED
        self.calls: list[tuple[str, object]] = []
        self.finalize_roots: dict[int, str] = {}
        self.fail_next_record_aggregation: int = 0
        self.fail_next_finalize_round: int = 0
        self.fail_next_create_round: int = 0
        self.fail_next_submit_update: int = 0

    def register_client(self, cid: str, _pubkey: str) -> bool:
        with self.lock:
            self.clients.add(cid)
            self.calls.append(("register_client", cid))
            return True

    def create_round(self, round_id: int, _model_version: str) -> bool:
        with self.lock:
            self.calls.append(("create_round", round_id))
            if self.fail_next_create_round > 0:
                self.fail_next_create_round -= 1
                return False
            self.rounds.setdefault(round_id, "CREATED")
            return True

    def activate_round(self, round_id: int) -> bool:
        with self.lock:
            self.calls.append(("activate_round", round_id))
            if self.rounds.get(round_id) == "ACTIVE":
                return True
            assert self.rounds.get(round_id) == "CREATED", f"round {round_id} not CREATED"
            self.rounds[round_id] = "ACTIVE"
            return True

    def submit_update(
        self, update_id: str, round_id: int, cid: str, _artifact_hash: str, _nonce: str
    ) -> bool:
        with self.lock:
            self.calls.append(("submit_update", update_id))
            if self.fail_next_submit_update > 0:
                self.fail_next_submit_update -= 1
                return False
            assert cid in self.clients, f"client {cid} not registered"
            assert self.rounds.get(round_id) == "ACTIVE", f"round {round_id} not ACTIVE"
            if update_id not in self.updates:
                self.updates[update_id] = "SUBMITTED"
            return True

    def mark_verification_state(self, update_id: str, is_valid: bool, _reason: str = "") -> bool:
        with self.lock:
            self.calls.append(("mark_verification_state", update_id))
            status = self.updates.get(update_id)
            if status in ("VERIFIED", "AGGREGATED"):
                return bool(is_valid)
            if status == "REJECTED":
                return not bool(is_valid)
            assert status == "SUBMITTED", f"UpdateRegistry: must be submitted (got {status})"
            self.updates[update_id] = "VERIFIED" if is_valid else "REJECTED"
            return True

    def record_aggregation(self, update_id: str) -> bool:
        with self.lock:
            self.calls.append(("record_aggregation", update_id))
            if self.fail_next_record_aggregation > 0:
                self.fail_next_record_aggregation -= 1
                return False
            status = self.updates.get(update_id)
            if status == "AGGREGATED":
                return True
            assert status == "VERIFIED", f"UpdateRegistry: must be verified (got {status})"
            self.updates[update_id] = "AGGREGATED"
            return True

    def finalize_round(self, round_id: int, _model_version: str, merkle_root: str = "") -> bool:
        with self.lock:
            self.calls.append(("finalize_round", round_id))
            self.finalize_roots[round_id] = merkle_root
            if self.fail_next_finalize_round > 0:
                self.fail_next_finalize_round -= 1
                return False
            if self.rounds.get(round_id) == "FINALIZED":
                return True
            assert self.rounds.get(round_id) == "ACTIVE", f"round {round_id} not ACTIVE"
            self.rounds[round_id] = "FINALIZED"
            return True


class _FlakyStorage:
    def __init__(self, fail_times: int = 0, fail_global_times: int = 0) -> None:
        self.fail_times = fail_times
        self.fail_global_times = fail_global_times
        self.saved: list[tuple[int, str | None, str | None]] = []

    def save_artifact(self, data, _model_version, round_id, client_id=None, update_id=None):
        if client_id is None and self.fail_global_times > 0:
            self.fail_global_times -= 1
            raise requests.exceptions.ReadTimeout("simulated global IPFS timeout")
        if self.fail_times > 0:
            self.fail_times -= 1
            raise requests.exceptions.ReadTimeout("simulated IPFS timeout")
        self.saved.append((round_id, client_id, update_id))
        return type(
            "Artifact",
            (),
            {"uri": f"ipfs://cid-{round_id}-{client_id or 'global'}", "sha256_hash": compute_sha256(data)},
        )()


# ---------------------------------------------------------------------------
# 1. Transaction ordering & precondition guards
# ---------------------------------------------------------------------------


def test_blockchain_client_blocks_mark_verification_before_submission():
    """mark_verification_state must never send a tx when on-chain status is None (0)."""
    bc = BlockchainClient.__new__(BlockchainClient)
    bc._tx_lock = threading.RLock()
    bc._pending_transactions = {}
    bc.update_registry = MagicMock()
    bc.update_registry.functions.getUpdate.return_value.call.return_value = (1, "c1", "h", "n", 0)
    bc._send_tx_with_retry = MagicMock()

    ok = bc.mark_verification_state("update_c1_1", True)
    assert ok is False
    bc._send_tx_with_retry.assert_not_called()


def test_blockchain_client_blocks_record_aggregation_before_verified():
    """record_aggregation must never send a tx when on-chain status != Verified (2)."""
    bc = BlockchainClient.__new__(BlockchainClient)
    bc._tx_lock = threading.RLock()
    bc._pending_transactions = {}
    bc.update_registry = MagicMock()
    bc.update_registry.functions.getUpdate.return_value.call.return_value = (1, "c1", "h", "n", 1)
    bc._send_tx_with_retry = MagicMock()

    ok = bc.record_aggregation("update_c1_1")
    assert ok is False
    bc._send_tx_with_retry.assert_not_called()


def test_blockchain_client_reconciles_interrupted_tx_without_resending():
    """When receipt lookup times out after broadcast, reconcile_pending resolves it without re-sending."""
    bc = BlockchainClient.__new__(BlockchainClient)
    bc._tx_lock = threading.RLock()
    bc._nonce_lock = threading.Lock()
    bc._next_nonce = 7
    bc.max_retries = 2
    bc.finality_blocks = 1
    bc.transaction_recorder = MagicMock()
    bc._pending_transactions = {}
    bc._rpc_urls = ["http://localhost:8545"]
    bc._rpc_index = 0

    bc.account = MagicMock()
    bc.account.address = "0xCoordinator"
    signed = MagicMock()
    signed.raw_transaction = b"raw"
    bc.account.sign_transaction.return_value = signed

    bc.w3 = MagicMock()
    tx_hash = MagicMock()
    tx_hash.hex.return_value = "0xdeadbeef"
    bc.w3.eth.send_raw_transaction.return_value = tx_hash
    bc.w3.eth.wait_for_transaction_receipt.side_effect = TimeoutError("rpc timeout")

    contract_fn = MagicMock()
    contract_fn.build_transaction.return_value = {"nonce": 7}

    # First call broadcasts and times out waiting for receipt -> recorded PENDING, returns False
    assert (
        bc._send_tx_with_retry(
            contract_fn,
            "submit_update(u1)",
            contract_name="UpdateRegistry",
            function_name="submitUpdate",
            entity_id="u1",
            entity_type="update",
        )
        is False
    )
    assert "UpdateRegistry:submitUpdate:update:u1" in bc._pending_transactions
    assert bc.w3.eth.send_raw_transaction.call_count == 1

    # Second call reconciles the pending receipt -> CONFIRMED without calling send_raw_transaction again
    receipt = MagicMock()
    receipt.status = 1
    receipt.blockNumber = 10
    bc.w3.eth.get_transaction_receipt.return_value = receipt
    bc.w3.eth.block_number = 10
    resolved = bc.reconcile_pending()
    assert resolved == {"UpdateRegistry:submitUpdate:update:u1": "CONFIRMED"}
    assert bc._pending_transactions == {}
    assert bc.w3.eth.send_raw_transaction.call_count == 1


@pytest.mark.usefixtures("fresh_db")
def test_outbox_defers_verification_until_submission_is_submitted():
    """Outbox must not claim UPDATE_VERIFICATION until UPDATE_SUBMISSION is SUBMITTED."""
    persistence = CoordinatorPersistence()
    uid = f"u_{uuid.uuid4().hex[:8]}"
    persistence.ensure_federation(1, 3)
    acquire_test_lease(persistence)
    persistence.register_client("c1", "pk1", {})
    persistence.start_round(1, "initial")
    persistence.record_update(
        uid,
        "c1",
        1,
        "ipfs://cid1",
        "sha256:abc",
        10,
        {"loss": 0.2},
        "c1:1:12345678",
        verified=False,
        blockchain_events=[
            {
                "id": f"outbox_update_{uid}",
                "idempotency_key": f"update:{uid}",
                "event_type": "UPDATE_SUBMISSION",
                "status": "PENDING",
                "payload": {"update_id": uid},
            },
            {
                "id": f"outbox_proof_{uid}",
                "idempotency_key": f"proof:{uid}",
                "event_type": "UPDATE_VERIFICATION",
                "status": "PENDING",
                "payload": {"update_id": uid},
            },
        ],
    )

    claimed = persistence.claim_blockchain_events(limit=10)
    assert [e["event_type"] for e in claimed] == ["UPDATE_SUBMISSION"]

    # While submission is PROCESSING or RETRY, verification must still wait
    persistence.mark_blockchain_retry(f"outbox_update_{uid}", "rpc down")
    assert persistence.claim_blockchain_events(limit=10) == []

    # Once submission is marked SUBMITTED, verification becomes claimable
    persistence.mark_blockchain_processed(f"outbox_update_{uid}", "0xsub")
    claimed_after = persistence.claim_blockchain_events(limit=10)
    assert [e["event_type"] for e in claimed_after] == ["UPDATE_VERIFICATION"]


@pytest.mark.usefixtures("fresh_db")
def test_restore_state_reclaims_stale_processing_outbox_events():
    """Coordinator restart must reset in-flight PROCESSING outbox rows to RETRY."""
    persistence = CoordinatorPersistence()
    persistence.ensure_federation(1, 1)
    acquire_test_lease(persistence)
    key = f"round:1:commit:{uuid.uuid4().hex[:6]}"
    persistence.enqueue_blockchain_event("ROUND_COMMIT", key, {"round_id": 1}, status="PROCESSING")

    assert persistence.claim_blockchain_events(limit=10) == []
    persistence.restore_state()
    claimed = persistence.claim_blockchain_events(limit=10)
    assert len(claimed) == 1
    assert claimed[0]["event_type"] == "ROUND_COMMIT"


# ---------------------------------------------------------------------------
# 2. Duplicate submissions, transient OSError handling & rollback
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("fresh_db")
def test_transient_storage_failure_returns_false_and_allows_retry(monkeypatch):
    """An IPFS timeout during submit_update must return False (not True) and allow clean retry."""
    monkeypatch.setattr(server, "CHAIN_CALL_RETRY_BASE_SECONDS", 0.0)
    monkeypatch.setattr(server, "CHAIN_CALL_MAX_RETRIES", 2)
    persistence = CoordinatorPersistence()
    persistence.ensure_federation(1, 1)
    acquire_test_lease(persistence)
    storage = _FlakyStorage(fail_times=1)
    chain = _StrictContractChain()
    ident = ClientIdentity.generate("client_001")

    state = CoordinatorState(
        min_clients=1,
        num_rounds=1,
        blockchain_client=chain,
        storage_client=storage,
        persistence=persistence,
        require_signatures=True,
    )
    assert state.register_client("client_001", {"pubkey": ident.public_key_b64})
    signer = UpdateSigner(ident, "fed-default")

    signed1 = signer.sign(
        round_id=1, model_version="initial", parameters=[[1.0]], num_examples=5, metrics={"loss": 0.4}
    )
    # First attempt fails due to simulated IPFS timeout -> MUST return False
    assert (
        state.submit_update(
            "client_001",
            1,
            signed1.parameters,
            signed1.num_examples,
            signed1.metrics,
            metadata=signed1.metadata.to_dict(),
            signature=signed1.signature_b64,
        )
        is False
    )
    assert "client_001" not in state.pending_updates
    assert "client_001" not in state._inflight_updates

    # Client can retry cleanly and succeed
    signed2 = signer.sign(
        round_id=1, model_version="initial", parameters=[[2.0]], num_examples=5, metrics={"loss": 0.3}
    )
    assert (
        state.submit_update(
            "client_001",
            1,
            signed2.parameters,
            signed2.num_examples,
            signed2.metrics,
            metadata=signed2.metadata.to_dict(),
            signature=signed2.signature_b64,
        )
        is True
    )
    assert state.current_round == 2
    assert state._done_event.is_set()


@pytest.mark.usefixtures("fresh_db")
def test_transient_chain_submit_failure_rolls_back_unsubmitted_db_row(monkeypatch):
    """Failed on-chain submit_update must roll back unsubmitted DB rows so retry with new nonce succeeds."""
    monkeypatch.setattr(server, "CHAIN_CALL_RETRY_BASE_SECONDS", 0.0)
    monkeypatch.setattr(server, "CHAIN_CALL_MAX_RETRIES", 1)
    persistence = CoordinatorPersistence()
    persistence.ensure_federation(1, 1)
    acquire_test_lease(persistence)
    storage = _FlakyStorage(fail_times=0)
    chain = _StrictContractChain()
    chain.fail_next_submit_update = 1
    ident = ClientIdentity.generate("client_001")

    state = CoordinatorState(
        min_clients=1,
        num_rounds=1,
        blockchain_client=chain,
        storage_client=storage,
        persistence=persistence,
        require_signatures=True,
    )
    assert state.register_client("client_001", {"pubkey": ident.public_key_b64})
    signer = UpdateSigner(ident, "fed-default")

    signed1 = signer.sign(
        round_id=1, model_version="initial", parameters=[[1.0]], num_examples=5, metrics={"loss": 0.4}
    )
    assert (
        state.submit_update(
            "client_001",
            1,
            signed1.parameters,
            signed1.num_examples,
            signed1.metrics,
            metadata=signed1.metadata.to_dict(),
            signature=signed1.signature_b64,
        )
        is False
    )
    with SessionLocal() as db:
        assert db.get(Update, "update_client_001_1") is None

    # Retry with a different nonce / weights must succeed without CONFLICTING_DUPLICATE_UPDATE
    signed2 = signer.sign(
        round_id=1, model_version="initial", parameters=[[3.0]], num_examples=5, metrics={"loss": 0.2}
    )
    assert (
        state.submit_update(
            "client_001",
            1,
            signed2.parameters,
            signed2.num_examples,
            signed2.metrics,
            metadata=signed2.metadata.to_dict(),
            signature=signed2.signature_b64,
        )
        is True
    )
    with SessionLocal() as db:
        upd = db.get(Update, "update_client_001_1")
        assert upd is not None
        assert upd.status == UpdateStatus.AGGREGATED


def test_round_instructions_inactive_while_inflight():
    """get_round_instructions must report inactive while client's submission is inflight."""
    state = CoordinatorState(min_clients=1, num_rounds=2, require_signatures=False)
    assert state.register_client("c1", {})
    state.global_parameters = [[1.0, 2.0]]

    with state.lock:
        state._inflight_updates.add("c1")
    instr = state.get_round_instructions("c1")
    assert instr["is_active"] is False
    assert instr["global_parameters"] == []


# ---------------------------------------------------------------------------
# 3. IPFS retries & Client HTTP retry behavior
# ---------------------------------------------------------------------------


@patch("trustfl_storage.client.time.sleep")
@patch("trustfl_storage.client.requests.post")
def test_ipfs_storage_retries_transient_timeout(mock_post, _mock_sleep):
    client = IPFSStorageClient("http://mock-ipfs:5001")
    ok_resp = MagicMock()
    ok_resp.json.return_value = {"Hash": "QmRecovered"}
    ok_resp.raise_for_status = MagicMock()

    mock_post.side_effect = [
        requests.exceptions.ReadTimeout("timeout 1"),
        requests.exceptions.ConnectionError("conn reset"),
        ok_resp,
    ]
    meta = client.save_artifact(b"weights", "v1", 1)
    assert meta.uri == "ipfs://QmRecovered"
    assert mock_post.call_count == 3


def test_client_agent_regenerates_request_nonce_and_reuses_trained_params():
    """Retries must generate fresh X-TrustFL-Nonce per attempt and reuse trained weights on transient /submit failure."""
    identity = ClientIdentity.generate("retry-client")
    train_calls = {"n": 0}

    def train_fn(_round_id, _params, _cfg):
        train_calls["n"] += 1
        return [[0.5, 0.5]], 10, {"loss": 0.25}

    agent = DistributedClientAgent(
        client_id="retry-client",
        coordinator_url="http://127.0.0.1:8100",
        train_fn=train_fn,
        max_retries=2,
        retry_delay=0.0,
        connection_timeout_seconds=0.5,
        identity=identity,
    )

    seen_nonces: list[str] = []

    def fake_urlopen(req, timeout=None, context=None):  # noqa: ARG001
        if req.get_header("X-trustfl-client-id") == "retry-client":
            seen_nonces.append(req.get_header("X-trustfl-nonce"))
            if len(seen_nonces) == 1:
                raise TimeoutError("timed out")
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.read.return_value = b'{"ok":true}'
        return resp

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = agent._post("/heartbeat", {"client_id": "retry-client", "status": "IDLE"})
    assert res == {"ok": True}
    assert len(seen_nonces) == 2
    assert seen_nonces[0] != seen_nonces[1]

    # Now verify step() caches trained params across transient /submit failure
    with (
        patch.object(agent, "_heartbeat"),
        patch.object(agent, "_get_status", return_value={"status": "ROUND_ACTIVE"}),
        patch.object(
            agent,
            "_get_round_instructions",
            return_value={
                "is_active": True,
                "round_id": 1,
                "global_parameters": [],
                "config": {"model_version": "initial"},
            },
        ),
        patch.object(agent, "_submit_update", side_effect=[False, True]) as submit_mock,
    ):
        assert agent.step() is False
        assert agent.step() is True
    assert train_calls["n"] == 1
    assert submit_mock.call_count == 2


# ---------------------------------------------------------------------------
# 4. Interrupted COMMITTING recovery & multi-round finalization
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("fresh_db")
def test_interrupted_committing_round_recovers_all_three_rounds(monkeypatch):
    """If IPFS upload, record_aggregation, finalize_round, or next-round creation fails in Round 2,
    Round 2 must NOT remain stuck in COMMITTING and Round 3 must finalize cleanly.
    """
    monkeypatch.setattr(server, "CHAIN_CALL_RETRY_BASE_SECONDS", 0.0)
    monkeypatch.setattr(server, "CHAIN_CALL_MAX_RETRIES", 1)
    monkeypatch.setattr(server, "FINALIZE_RETRY_BASE_SECONDS", 0.0)
    monkeypatch.setattr(server, "FINALIZE_MAX_RETRIES", 6)

    persistence = CoordinatorPersistence()
    persistence.ensure_federation(3, 3)
    acquire_test_lease(persistence)
    storage = _FlakyStorage(fail_times=0)
    chain = _StrictContractChain()

    state = CoordinatorState(
        min_clients=3,
        num_rounds=3,
        blockchain_client=chain,
        storage_client=storage,
        persistence=persistence,
        require_signatures=True,
    )
    identities = {cid: ClientIdentity.generate(cid) for cid in ("client_001", "client_002", "client_003")}
    signers = {cid: UpdateSigner(ident, "fed-default") for cid, ident in identities.items()}
    for cid, ident in identities.items():
        assert state.register_client(cid, {"pubkey": ident.public_key_b64})

    def submit_signed(cid: str, round_id: int, val: float, loss: float) -> bool:
        ver = hash_parameters(state.global_parameters) if state.global_parameters else "initial"
        s = signers[cid].sign(
            round_id=round_id,
            model_version=ver,
            parameters=[[val]],
            num_examples=10,
            metrics={"loss": loss},
        )
        return state.submit_update(
            cid,
            round_id,
            s.parameters,
            s.num_examples,
            s.metrics,
            metadata=s.metadata.to_dict(),
            signature=s.signature_b64,
        )

    # Round 1 succeeds normally
    for idx, cid in enumerate(("client_001", "client_002", "client_003"), start=1):
        assert submit_signed(cid, 1, float(idx), 0.5)
    assert state.current_round == 2

    # Round 2: clients submit, then global IPFS upload fails once, record_aggregation fails once,
    # finalize_round fails once, and Round 3 create_round fails once!
    assert submit_signed("client_001", 2, 1.0, 0.4)
    assert submit_signed("client_002", 2, 2.0, 0.4)

    storage.fail_global_times = 1  # Global model IPFS upload times out during Round 2 commit
    chain.fail_next_record_aggregation = 1
    chain.fail_next_finalize_round = 1
    chain.fail_next_create_round = 1

    assert submit_signed("client_003", 2, 3.0, 0.4)
    # Round 2 entered COMMITTING and scheduled recovery rather than wedging permanently
    assert state.current_round == 2
    assert state._finalization_pending is True
    assert len(state.round_history) == 2

    # Subsequent monitor_tick calls recover each failed sub-step without re-aggregating
    for _ in range(5):
        if state.current_round == 3 and state._round_active:
            break
        state._next_finalization_retry = 0
        state.monitor_tick()

    assert state.current_round == 3
    assert state._round_active is True
    assert state._finalization_pending is False
    assert len(state.round_history) == 2

    # Round 3 completes cleanly
    for idx, cid in enumerate(("client_001", "client_002", "client_003"), start=1):
        assert submit_signed(cid, 3, float(idx + 1), 0.2)

    assert state.wait_until_done(timeout=1.0)
    assert state.current_round == 4
    assert len(state.round_history) == 3

    with SessionLocal() as db:
        for r_num in (1, 2, 3):
            row = db.get(Round, f"{persistence.federation_id}_round{r_num}")
            assert row is not None
            assert row.status == RoundStatus.FINALIZED
            assert row.global_model_artifact_id == f"{persistence.federation_id}_global_{r_num}"
        assert chain.rounds[1] == "FINALIZED"
        assert chain.rounds[2] == "FINALIZED"
        assert chain.rounds[3] == "FINALIZED"


@pytest.mark.usefixtures("fresh_db")
def test_http_server_completes_three_rounds_with_three_clients_via_deferred_aggregation(monkeypatch):
    """End-to-end HTTP server multi-round check with deferred aggregation and strict chain ordering."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("COORDINATOR_INSECURE_DEV_AUTH", "true")
    monkeypatch.setenv("COORDINATOR_ENROLLMENT_TOKEN", "")
    persistence = CoordinatorPersistence()
    persistence.ensure_federation(3, 3)
    acquire_test_lease(persistence)
    storage = _FlakyStorage()
    chain = _StrictContractChain()

    srv = CoordinatorServer(
        host="127.0.0.1",
        port=0,
        min_clients=3,
        num_rounds=3,
        round_timeout_seconds=30.0,
        heartbeat_timeout_seconds=30.0,
        monitor_interval_seconds=0.05,
        blockchain_client=chain,
        storage_client=storage,
        persistence=persistence,
        require_signatures=True,
        require_zkp=False,
    )
    port = srv._httpd.server_address[1]
    srv.start()
    http = requests.Session()
    http.trust_env = False
    try:
        identities = {cid: ClientIdentity.generate(cid) for cid in ("client_001", "client_002", "client_003")}
        signers = {cid: UpdateSigner(ident, "fed-default") for cid, ident in identities.items()}
        for cid, ident in identities.items():
            r = http.post(
                f"http://127.0.0.1:{port}/register",
                json={
                    "client_id": cid,
                    "capabilities": {"pubkey": ident.public_key_b64},
                },
                timeout=5,
            )
            assert r.status_code == 200 and r.json()["accepted"] is True

        for round_num in (1, 2, 3):
            deadline = time.monotonic() + 10.0
            instr = None
            while time.monotonic() < deadline:
                st = http.get(f"http://127.0.0.1:{port}/status", timeout=5).json()
                if st["current_round"] == round_num:
                    instr = http.get(
                        f"http://127.0.0.1:{port}/round/instructions/client_001",
                        headers={"X-TrustFL-Client-ID": "client_001"},
                        timeout=5,
                    ).json()
                    if instr["is_active"]:
                        break
                time.sleep(0.05)
            assert instr and instr["is_active"]
            model_ver = instr["config"]["model_version"]

            for idx, cid in enumerate(("client_001", "client_002", "client_003"), start=1):
                s = signers[cid].sign(
                    round_id=round_num,
                    model_version=model_ver,
                    parameters=[[float(round_num + idx)]],
                    num_examples=10,
                    metrics={"loss": 0.1},
                )
                submit_body = json.dumps(
                    {
                        "client_id": cid,
                        "round_id": round_num,
                        "parameters": s.parameters,
                        "num_examples": s.num_examples,
                        "metrics": s.metrics,
                        "metadata": s.metadata.to_dict(),
                        "signature": s.signature_b64,
                    }
                ).encode()
                r = http.post(
                    f"http://127.0.0.1:{port}/submit",
                    data=submit_body,
                    headers=signed_headers(identities[cid], "POST", "/submit", submit_body),
                    timeout=5,
                )
                assert r.status_code == 200 and r.json()["accepted"] is True

        assert srv.state.wait_until_done(timeout=10.0)
        assert len(srv.state.round_history) == 3
        for r_num in (1, 2, 3):
            assert chain.rounds[r_num] == "FINALIZED"
        # The root sent to the chain is the Merkle root stored with the round, not the model hash.
        with SessionLocal() as db:
            for r_num in (1, 2, 3):
                row = db.get(Round, f"fed-default_round{r_num}")
                assert row is not None and row.merkle_root
                assert chain.finalize_roots[r_num] == row.merkle_root
                assert len(row.merkle_root) == 64
                assert chain.finalize_roots[r_num] != row.model_version
    finally:
        srv.stop()
