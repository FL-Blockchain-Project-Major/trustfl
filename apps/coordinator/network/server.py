"""
Coordinator HTTP server for distributed TrustFL.

The server implements a simple REST-like protocol over plain TCP sockets
using Python's built-in http.server — no framework dependencies.

State machine:
  WAITING      → round has not started yet (< min_clients registered)
  ROUND_ACTIVE → training in progress, clients are submitting updates
  DONE         → all rounds completed

A background monitor thread fires every 0.5 s to:
  • detect round timeouts (aggregate with whatever is available)
  • evict clients that have missed heartbeats
"""

from __future__ import annotations

import base64
import gc
import hmac
import json
import logging
import math
import os
import threading
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from trustfl_crypto.request_auth import (
    PerClientConcurrencyLimiter,
    body_sha256_hex,
    build_request_signature_payload,
    read_body_with_deadline,
    verify_client_id_binding,
)

from packages.env_safety import get_environment, is_production_like, validate_production_safety

try:
    from trustfl_observability import metrics as observability_metrics
except ImportError:

    class _FallbackMetrics:
        @staticmethod
        def inc(*_args, **_kwargs) -> None:
            pass

        @staticmethod
        def observe(*_args, **_kwargs) -> None:
            pass

    observability_metrics = _FallbackMetrics()  # type: ignore[assignment]

from apps.coordinator.zkp_verifier import ZKPVerifier, field_from_text
from packages.blockchain.trustfl_blockchain.tx_policy import (
    PermanentChainError,
    classify_chain_error,
)
from packages.crypto.trustfl_crypto.canonical import (
    canonical_artifact_bytes,
    hash_parameters,
)
from packages.crypto.trustfl_crypto.keys import PublicKeyRegistry
from packages.crypto.trustfl_crypto.signer import SignedUpdate
from packages.crypto.trustfl_crypto.verifier import UpdateVerifier

from .protocol import (
    HeartbeatRequest,
    HeartbeatResponse,
    RegisterRequest,
    RegisterResponse,
    SubmitUpdateRequest,
    SubmitUpdateResponse,
)

logger = logging.getLogger(__name__)

MAX_NUM_EXAMPLES = int(os.getenv("FL_MAX_NUM_EXAMPLES_PER_UPDATE", "1000000"))
MAX_CLIENT_WEIGHT_SHARE = float(os.getenv("FL_MAX_CLIENT_WEIGHT_SHARE", "0.5"))
# Maximum L2 norm of (client update - current global model). 0 disables clipping.
MAX_UPDATE_NORM = float(os.getenv("FL_MAX_UPDATE_NORM", "0"))
# A signed client may report TRAINING while it performs real local work. Keep
# the lease bounded so an enrolled client cannot block a federation forever.
MAX_TRAINING_LEASE_SECONDS = float(os.getenv("FL_MAX_TRAINING_LEASE_SECONDS", "300"))
# Transient chain/storage failures are retried this many times before the submit
# is reported as retryable (never recorded as a permanent rejection).
CHAIN_CALL_MAX_RETRIES = int(os.getenv("FL_CHAIN_CALL_MAX_RETRIES", "5"))
CHAIN_CALL_RETRY_BASE_SECONDS = float(os.getenv("FL_CHAIN_CALL_RETRY_BASE_SECONDS", "1"))
FINALIZE_MAX_RETRIES = int(os.getenv("FL_FINALIZE_MAX_RETRIES", "5"))
FINALIZE_RETRY_BASE_SECONDS = float(os.getenv("FL_FINALIZE_RETRY_BASE_SECONDS", "1"))
INITIAL_MODEL_VERSION = "initial"
REQUEST_AUTH_PROTOCOL_VERSION = "2"
INITIAL_MODEL_VERSIONS = frozenset(
    value.strip()
    for value in os.getenv("FL_INITIAL_MODEL_VERSIONS", "initial,model-v1").split(",")
    if value.strip()
)


def _wire_message(*parts: str) -> bytes:
    """Canonical, unambiguous message format for coordinator HTTP proofs."""
    return "|".join(parts).encode("utf-8")


def _verify_public_key_signature(public_key_b64: str, message: bytes, signature_b64: str) -> bool:
    """Verify an Ed25519 proof without first trusting the supplied identity."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64)).verify(
            base64.b64decode(signature_b64), message
        )
        return True
    except (TypeError, ValueError):
        return False
    except Exception:
        return False


# ---------------------------------------------------------------------------
# FedAvg helper (inline — no external dep)
# ---------------------------------------------------------------------------


def _clip_update_norms(
    updates: list[dict[str, Any]],
    reference_parameters: list[list[float]] | None,
) -> list[dict[str, Any]]:
    """Scale each update's delta from the global model down to MAX_UPDATE_NORM.

    A valid signature proves who sent an update, not that it is sane. Without a
    bound, one enrolled client can send weights x1000 and dominate the average.
    """
    if MAX_UPDATE_NORM < 0:
        raise ValueError("FL_MAX_UPDATE_NORM must be >= 0")
    if MAX_UPDATE_NORM == 0:
        return updates
    shape = [len(layer) for layer in updates[0]["parameters"]]
    ref = reference_parameters
    if not ref or [len(layer) for layer in ref] != shape:
        ref = [[0.0] * n for n in shape]  # first round / no usable reference: bound absolute norm
    clipped: list[dict[str, Any]] = []
    for u in updates:
        norm = math.sqrt(
            sum(
                (float(v) - float(r)) ** 2
                for layer, ref_layer in zip(u["parameters"], ref, strict=True)
                for v, r in zip(layer, ref_layer, strict=True)
            )
        )
        if norm > MAX_UPDATE_NORM:
            scale = MAX_UPDATE_NORM / norm
            logger.warning(
                "Clipped update from %s: delta norm %.4g exceeds %.4g",
                u.get("client_id", "?"),
                norm,
                MAX_UPDATE_NORM,
            )
            u = {
                **u,
                "parameters": [
                    [
                        float(r) + (float(v) - float(r)) * scale
                        for v, r in zip(layer, ref_layer, strict=True)
                    ]
                    for layer, ref_layer in zip(u["parameters"], ref, strict=True)
                ],
            }
        clipped.append(u)
    return clipped


def _fedavg(
    updates: list[dict[str, Any]],
    reference_parameters: list[list[float]] | None = None,
) -> list[list[float]]:
    """
    Weighted average of parameter updates.
    Each update: {"parameters": [[...], ...], "num_examples": int}
    """
    if not updates:
        raise ValueError("At least one update is required")
    # Sort updates by client_id (or update_id) to make FedAvg order-independent (floating-point
    # summation is not associative). This ensures reproducible results regardless of
    # client submission order.
    updates = sorted(updates, key=lambda u: str(u.get("client_id", u.get("update_id", ""))))
    reference = updates[0]["parameters"]
    if not isinstance(reference, list) or any(not isinstance(layer, list) for layer in reference):
        raise ValueError("Update parameters must be a list of layers")
    for update in updates:
        examples = update.get("num_examples")
        parameters = update.get("parameters")
        if not isinstance(examples, int) or examples <= 0:
            raise ValueError("num_examples must be a positive integer")
        if len(parameters) != len(reference):
            raise ValueError("All updates must have the same number of layers")
        for expected, layer in zip(reference, parameters, strict=True):
            if len(layer) != len(expected):
                raise ValueError("All update layers must have matching shapes")
            if any(
                not isinstance(value, (int, float)) or not math.isfinite(value) for value in layer
            ):
                raise ValueError("Update parameters must be finite numbers")

    updates = _clip_update_norms(updates, reference_parameters)

    if not 0 < MAX_CLIENT_WEIGHT_SHARE <= 1:
        raise ValueError("FL_MAX_CLIENT_WEIGHT_SHARE must be in (0, 1]")
    claimed = [u["num_examples"] for u in updates]
    # Clip only at aggregation, after every submission is known.  This makes
    # weighting deterministic regardless of submit order and prevents a
    # self-reported count from taking more than the configured final share.
    effective = []
    for examples in claimed:
        other_total = sum(claimed) - examples
        cap = (
            (MAX_CLIENT_WEIGHT_SHARE / (1 - MAX_CLIENT_WEIGHT_SHARE)) * other_total
            if MAX_CLIENT_WEIGHT_SHARE < 1
            else examples
        )
        effective.append(min(examples, max(1, int(cap))))
    total_examples = sum(effective)

    num_layers = len(updates[0]["parameters"])
    try:
        import numpy as np
    except ImportError:
        np = None  # type: ignore[assignment]

    aggregated: list[list[float]] = []
    for layer_idx in range(num_layers):
        layer_len = len(updates[0]["parameters"][layer_idx])
        if np is not None:
            layer_acc = np.zeros(layer_len, dtype=np.float64)
            for u, examples in zip(updates, effective, strict=True):
                weight = examples / total_examples
                layer_acc += weight * np.asarray(u["parameters"][layer_idx], dtype=np.float64)
            aggregated.append(layer_acc.tolist())
        else:
            layer_avg = [0.0] * layer_len
            for u, examples in zip(updates, effective, strict=True):
                weight = examples / total_examples
                for i, v in enumerate(u["parameters"][layer_idx]):
                    layer_avg[i] += weight * v
            aggregated.append(layer_avg)
    return aggregated


# ---------------------------------------------------------------------------
# Coordinator state (thread-safe FSM)
# ---------------------------------------------------------------------------


class CoordinatorState:
    """
    Thread-safe state container.

    Rounds are 1-indexed internally:
      current_round == 0      → WAITING (not yet started)
      0 < current_round <= N  → ROUND_ACTIVE
      current_round == N+1    → DONE
    """

    def __init__(
        self,
        min_clients: int = 2,
        num_rounds: int = 3,
        round_timeout_seconds: float = 60.0,
        heartbeat_timeout_seconds: float = 30.0,
        blockchain_client=None,
        require_signatures: bool | None = None,
        storage_client=None,
        persistence=None,
        zkp_verifier: ZKPVerifier | None = None,
        require_zkp: bool | None = None,
    ) -> None:
        if not isinstance(min_clients, int) or isinstance(min_clients, bool) or min_clients < 1:
            raise ValueError(f"min_clients must be an integer >= 1 (got {min_clients!r})")
        self.min_clients = min_clients
        self.num_rounds = num_rounds
        self.round_timeout_seconds = round_timeout_seconds
        self.heartbeat_timeout_seconds = heartbeat_timeout_seconds
        self.blockchain_client = blockchain_client
        self.storage_client = storage_client
        self.persistence = persistence
        self.require_zkp = (
            require_zkp if require_zkp is not None else get_environment() == "production"
        )
        self.zkp_verifier = zkp_verifier
        if self.require_zkp and self.zkp_verifier is None:
            self.zkp_verifier = ZKPVerifier()
        self.require_signatures = (
            require_signatures
            if require_signatures is not None
            else os.getenv("COORDINATOR_REQUIRE_SIGNATURES", "true").lower() == "true"
        )
        self.key_registry = PublicKeyRegistry()
        self.update_verifier = UpdateVerifier(self.key_registry)

        self.lock = threading.Lock()
        self.current_round: int = 0  # 0 = not started
        self.round_start_time: float | None = None
        self.global_parameters: list[list[float]] = []
        self._global_model_version: str = INITIAL_MODEL_VERSION

        # cid → {"status": str, "last_heartbeat": float, "registered_at": float, "pubkey": str}
        self.registered_clients: dict[str, dict[str, Any]] = {}

        # cid → update dict (for the current round)
        self.pending_updates: dict[str, dict[str, Any]] = {}
        self.quarantined_updates: dict[str, dict[str, Any]] = {}
        self._inflight_updates: set[str] = set()
        self._inflight_nonces: set[str] = set()
        self._inflight_registrations: set[str] = set()
        self._aggregation_in_progress = False
        self._round_active = False
        self._pending_round_start: tuple[int, str] | None = None
        self._pending_commit: dict[str, Any] | None = None

        # History of completed rounds
        self.round_history: list[dict[str, Any]] = []
        self._finalization_pending = False
        self._finalization_attempts = 0
        self._next_finalization_retry: float | None = None
        self._terminal_error: str | None = None
        self._chain_permanent_failures: dict[str, int] = {}
        self._chain_failures_lock = threading.Lock()
        self._restored_round_status: str | None = None
        # HTTP request nonces are independent of update nonces.  They prevent
        # replay of signed read/heartbeat requests and are bounded by expiry.
        self._request_nonces: dict[str, float] = {}

        self.aborted: bool = False
        self.abort_reason: str | None = None
        self._done_event = threading.Event()
        self._monitor_wakeup = threading.Event()
        # Cleared by the dedicated lease-renewal thread.  Every externally
        # initiated state mutation checks this before doing work or I/O.
        self._lease_active = threading.Event()
        self._lease_active.set()
        if self.persistence:
            try:
                restored = self.persistence.restore_state() or {}
                self.current_round = int(restored.get("current_round", 0))
                self._restored_round_status = restored.get("current_round_status")
                self.registered_clients = restored.get("registered_clients", {})
                for cid, info in self.registered_clients.items():
                    if info.get("pubkey"):
                        self.key_registry.register(cid, info["pubkey"])
                recovery = restored.get("recovery_state", {})
                artifact = restored.get("global_artifact")
                if artifact and self.storage_client:
                    raw = self.storage_client.load_artifact(
                        artifact["uri"], artifact["sha256_hash"]
                    )
                    restored_parameters = json.loads(raw)
                    del raw
                    if hash_parameters(restored_parameters) != artifact["model_version"]:
                        raise ValueError("stored global-model version does not match artifact")
                    self.global_parameters = restored_parameters
                elif isinstance(recovery, dict) and recovery.get("global_parameters"):
                    self.global_parameters = recovery.get("global_parameters", [])
                if isinstance(recovery, dict):
                    restored_pending = recovery.get("pending_updates", {})
                    if isinstance(restored_pending, dict):
                        for p_entry in restored_pending.values():
                            if (
                                isinstance(p_entry, dict)
                                and not p_entry.get("parameters")
                                and p_entry.get("artifact_uri")
                                and p_entry.get("artifact_hash")
                                and self.storage_client
                            ):
                                u_raw = self.storage_client.load_artifact(
                                    p_entry["artifact_uri"], p_entry["artifact_hash"]
                                )
                                p_entry["parameters"] = json.loads(u_raw).get("parameters", [])
                                del u_raw
                        self.pending_updates = restored_pending
                    fin = recovery.get("finalization", {})
                    if isinstance(fin, dict) and fin.get("pending"):
                        self._finalization_pending = True
                        self._finalization_attempts = int(fin.get("attempts", 0))
                        self._next_finalization_retry = fin.get("next_retry_at")
                        self._terminal_error = fin.get("terminal_error")
                    pending_commit = recovery.get("pending_commit")
                    if isinstance(pending_commit, dict):
                        pending_commit["aggregated_uids"] = set(
                            pending_commit.get("aggregated_uids", [])
                        )
                        if not pending_commit.get("parameters") and self.global_parameters:
                            pending_commit["parameters"] = self.global_parameters
                        self._pending_commit = pending_commit
                self._global_model_version = (
                    hash_parameters(self.global_parameters)
                    if self.global_parameters
                    else INITIAL_MODEL_VERSION
                )
                if 0 < self.current_round <= self.num_rounds:
                    self._round_active = not self._finalization_pending
                    if self.require_signatures:
                        verifier_state = (
                            recovery.get("verifier", {}) if isinstance(recovery, dict) else {}
                        )
                        if verifier_state:
                            self.update_verifier.restore_state(verifier_state)
                        else:
                            self.update_verifier.set_round(
                                self.current_round,
                                {self._global_model_version}
                                if self.global_parameters
                                else set(INITIAL_MODEL_VERSIONS),
                            )
                if self.current_round > self.num_rounds:
                    self._done_event.set()
                logger.info(
                    "Restored coordinator state at round %d (%d clients)",
                    self.current_round,
                    len(self.registered_clients),
                )
            except Exception:
                logger.exception(
                    "Coordinator state recovery failed; refusing to serve with partial state"
                )
                raise
            self.reconcile_chain_state()

    def reconcile_chain_state(self) -> None:
        """Compare restored round state against TrainingRoundRegistry at startup."""
        mode = os.getenv("COORDINATOR_CHAIN_RECONCILE", "strict").strip().lower()
        if mode not in {"strict", "warn", "off"}:
            raise ValueError(
                f"Invalid COORDINATOR_CHAIN_RECONCILE={mode!r}; expected strict, warn, or off"
            )
        if mode == "off" or self.blockchain_client is None:
            return
        if not (0 < self.current_round <= self.num_rounds):
            return

        round_id = self.current_round
        db_status = self._restored_round_status or "COLLECTING"
        try:
            if hasattr(self.blockchain_client, "get_round_status"):
                chain_status = int(self.blockchain_client.get_round_status(round_id))
            elif hasattr(self.blockchain_client, "round_registry"):
                chain_status = int(
                    self.blockchain_client.round_registry.functions.getRound(round_id).call()[3]
                )
            else:
                raise RuntimeError("blockchain client does not expose round status lookup")
        except Exception as exc:
            msg = (
                f"the chain does not know round {round_id}: contracts were redeployed, "
                f"or the RPC or manifest is wrong (lookup error: {exc})"
            )
            if mode == "strict":
                logger.error("%s", msg)
                raise RuntimeError(msg) from exc
            logger.warning("%s (COORDINATOR_CHAIN_RECONCILE=warn; continuing)", msg)
            return

        if chain_status == 2:
            logger.info("Chain reconciliation OK: round %d is Active on-chain", round_id)
            return
        if chain_status == 1:
            logger.info(
                "Chain reconciliation: round %d is Created on-chain; activating idempotently",
                round_id,
            )
            try:
                ok = bool(self.blockchain_client.activate_round(round_id))
            except Exception as exc:
                ok = False
                err_detail = str(exc)
            else:
                err_detail = getattr(self.blockchain_client, "last_error", None) or "activate_round returned False"
            if not ok:
                msg = f"failed to activate Created round {round_id} during startup reconciliation: {err_detail}"
                if mode == "strict":
                    logger.error("%s", msg)
                    raise RuntimeError(msg)
                logger.warning("%s (COORDINATOR_CHAIN_RECONCILE=warn; continuing)", msg)
            return
        if chain_status == 0:
            msg = (
                f"the chain does not know round {round_id}: contracts were redeployed, "
                "or the RPC or manifest is wrong"
            )
            if mode == "strict":
                logger.error("%s", msg)
                raise RuntimeError(msg)
            logger.warning("%s (COORDINATOR_CHAIN_RECONCILE=warn; continuing)", msg)
            return
        if chain_status == 3:
            if db_status not in {"COMPLETED", "FINALIZED"}:
                msg = (
                    f"round {round_id} is already Finalized on-chain while the database shows "
                    f"it as {db_status}: database is behind the chain"
                )
                if mode == "strict":
                    logger.error("%s", msg)
                    raise RuntimeError(msg)
                logger.warning("%s (COORDINATOR_CHAIN_RECONCILE=warn; continuing)", msg)
            return
        msg = f"round {round_id} has unexpected on-chain status {chain_status}"
        if mode == "strict":
            logger.error("%s", msg)
            raise RuntimeError(msg)
        logger.warning("%s (COORDINATOR_CHAIN_RECONCILE=warn; continuing)", msg)

    def _record_chain_permanent_failure(self, function_name: str, error_text: str) -> None:
        with self._chain_failures_lock:
            self._chain_permanent_failures[function_name] = (
                self._chain_permanent_failures.get(function_name, 0) + 1
            )
        observability_metrics.inc(
            "trustfl_chain_permanent_failures_total", {"function": function_name}
        )
        logger.error(
            "Permanent blockchain failure in %s (outbox marked FAILED, automatic retry stopped): %s. "
            "Check deployed contracts, round state, and docs/runbooks/outbox_drain_replay.md.",
            function_name,
            error_text,
        )

    def _run_chain_call(self, label: str, function_name: str, fn: Any, *args: Any) -> None:
        def _is_permanent(err_text: str) -> bool:
            if getattr(self.blockchain_client, "last_error_permanent", False):
                return True
            return classify_chain_error(err_text) == "permanent"

        self._chain_call_with_retry(
            label,
            fn,
            *args,
            permanent_check=lambda exc: (
                isinstance(exc, PermanentChainError) or _is_permanent(str(exc))
            ),
            error_text_fn=lambda: getattr(self.blockchain_client, "last_error", None) or label,
            on_permanent=lambda msg: self._record_chain_permanent_failure(function_name, msg),
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @property
    def active_clients(self) -> list[str]:
        """Clients that are ONLINE (heartbeat OK)."""
        return [
            cid
            for cid, info in self.registered_clients.items()
            if info["status"] != "OFFLINE" and info.get("lifecycle", "ACTIVE") == "ACTIVE"
        ]

    def _status_label(self) -> str:
        if self.aborted:
            return "ABORTED"
        if self.current_round == 0:
            return "WAITING"
        if self.current_round > self.num_rounds:
            return "DONE"
        return "ROUND_ACTIVE"

    def fence_lease_loss(self) -> None:
        """Immediately make this instance read-only after a lease failure."""
        self._lease_active.clear()
        with self.lock:
            if not self.aborted:
                self._abort_locked("COORDINATOR_LEASE_LOST")

    def _accepting_state_changes(self) -> bool:
        if self._lease_active.is_set():
            return True
        logger.error("Rejecting state-changing request: coordinator lease is not active")
        return False

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register_client(self, cid: str, capabilities: dict[str, Any]) -> bool:
        """Reserve a new client before chain/DB I/O, then commit atomically."""
        if not self._accepting_state_changes():
            return False
        rotation_from: str | None = None
        with self.lock:
            pubkey = capabilities.get("pubkey") or capabilities.get("public_key")
            existing = self.registered_clients.get(cid)
            if existing and existing.get("pubkey") != pubkey:
                if (
                    get_environment() != "production"
                    or not self.persistence
                    or not hasattr(self.persistence, "authorized_client")
                ):
                    logger.warning("Rejecting key substitution for enrolled client %s", cid)
                    observability_metrics.inc(
                        "trustfl_client_registrations_total", {"result": "rejected"}
                    )
                    return False
                rotation_from = existing.get("pubkey")
                if cid in self._inflight_registrations:
                    return False
                self._inflight_registrations.add(cid)
            if cid not in self.registered_clients:
                if cid in self._inflight_registrations:
                    return False
                if self.require_signatures and not pubkey:
                    logger.warning("Rejecting client %s without a public key", cid)
                    observability_metrics.inc(
                        "trustfl_client_registrations_total", {"result": "rejected"}
                    )
                    return False
                if pubkey:
                    try:
                        self.key_registry.register(cid, pubkey)
                    except (TypeError, ValueError):
                        logger.warning("Rejecting client %s with an invalid public key", cid)
                        observability_metrics.inc(
                            "trustfl_client_registrations_total", {"result": "rejected"}
                        )
                        return False
                self._inflight_registrations.add(cid)
            elif rotation_from is None:
                # Re-registration after disconnect
                try:
                    if pubkey:
                        self.key_registry.register(cid, pubkey)
                except (TypeError, ValueError):
                    return False
                self.registered_clients[cid]["status"] = "ONLINE"
                self.registered_clients[cid]["lifecycle"] = "ACTIVE"
                self.registered_clients[cid]["last_heartbeat"] = time.time()
                self.registered_clients[cid]["capabilities"] = capabilities
                self.registered_clients[cid].pop("training_started_at", None)
                if self.persistence:
                    self.persistence.heartbeat(cid)
                logger.info("Client re-registered: %s", cid)
                return True
        try:
            if rotation_from is not None:
                try:
                    with self.persistence.authorized_client(cid) as authorization:
                        if (
                            not authorization
                            or not authorization.active
                            or not pubkey
                            or not hmac.compare_digest(authorization.public_key_b64, str(pubkey))
                        ):
                            if authorization:
                                self._deactivate_local_identity(cid, authorization.lifecycle)
                            else:
                                self._deactivate_local_identity(cid, "REVOKED")
                            return False
                except Exception:
                    logger.exception(
                        "Unable to verify current identity before key rotation for %s", cid
                    )
                    return False
            elif self.blockchain_client and not self.blockchain_client.register_client(cid, pubkey):
                return False
            if self.persistence:
                try:
                    self.persistence.register_client(cid, pubkey or "", capabilities)
                except (PermissionError, ValueError) as exc:
                    logger.warning("Client %s enrollment persistence rejected: %s", cid, exc)
                    return False
            with self.lock:
                if rotation_from is not None:
                    current = self.registered_clients.get(cid)
                    if not current or current.get("pubkey") != rotation_from:
                        return False
                    self.key_registry.register(cid, str(pubkey))
                    current.update(
                        {
                            "status": "ONLINE",
                            "lifecycle": "ACTIVE",
                            "last_heartbeat": time.time(),
                            "capabilities": capabilities,
                            "pubkey": pubkey,
                        }
                    )
                    self.pending_updates.pop(cid, None)
                else:
                    if cid in self.registered_clients:
                        return False
                    self.registered_clients[cid] = {
                        "status": "ONLINE",
                        "lifecycle": "ACTIVE",
                        "last_heartbeat": time.time(),
                        "registered_at": time.time(),
                        "capabilities": capabilities,
                        "pubkey": pubkey,
                    }
                self._inflight_registrations.discard(cid)
                before_round = self.current_round
                self._start_next_round_if_ready_locked()
                started_round = (
                    self.current_round if before_round == 0 and self.current_round == 1 else 0
                )
            logger.info("Client registered: %s", cid)
            observability_metrics.inc("trustfl_client_registrations_total", {"result": "accepted"})
            if started_round:
                if self._start_round_durable(started_round, INITIAL_MODEL_VERSION):
                    with self.lock:
                        self._pending_round_start = None
                        self._round_active = True
                        self.round_start_time = time.time()
                else:
                    with self.lock:
                        self._pending_round_start = (started_round, INITIAL_MODEL_VERSION)
                        self._round_active = False
                    self._monitor_wakeup.set()
            return True
        finally:
            with self.lock:
                self._inflight_registrations.discard(cid)

    # ------------------------------------------------------------------
    # Heartbeat
    # ------------------------------------------------------------------

    def heartbeat(self, cid: str, status: str) -> int | None:
        """Update last_heartbeat; return current_round or None if unknown."""
        if not self._accepting_state_changes():
            return None
        with self.lock:
            if cid not in self.registered_clients:
                return None
            if self.registered_clients[cid].get("lifecycle") != "ACTIVE":
                return None
            now = time.time()
            info = self.registered_clients[cid]
            info["last_heartbeat"] = now
            if status == "TRAINING":
                if info.get("status") != "TRAINING":
                    info["training_started_at"] = now
                info["status"] = "TRAINING"
            else:
                info["status"] = status if status != "OFFLINE" else "ONLINE"
                info.pop("training_started_at", None)
            return self.current_round

    # ------------------------------------------------------------------
    # Round instructions
    # ------------------------------------------------------------------

    def get_round_instructions(self, cid: str) -> dict[str, Any]:
        with self.lock:
            if cid not in self.registered_clients:
                raise PermissionError("client is not registered")
            if self.registered_clients[cid].get("lifecycle") != "ACTIVE":
                raise PermissionError("client identity is not active")
            is_active = (
                self.current_round > 0
                and self.current_round <= self.num_rounds
                and self._round_active
                and not self._aggregation_in_progress
                and not self._finalization_pending
                and cid not in self.pending_updates
                and cid not in self._inflight_updates
            )
            if self.global_parameters and not self._global_model_version:
                self._global_model_version = hash_parameters(self.global_parameters)
            model_version = (
                self._global_model_version if self.global_parameters else INITIAL_MODEL_VERSION
            )
            return {
                "is_active": is_active,
                "round_id": self.current_round,
                # Omit the 64MB global parameter payload on inactive polls to avoid
                # redundant JSON serialization and network saturation.
                "global_parameters": self.global_parameters if is_active else [],
                "config": {
                    "round": self.current_round,
                    "model_version": model_version,
                    "local_epochs": 1,
                },
            }

    # ------------------------------------------------------------------
    # Update submission
    # ------------------------------------------------------------------

    def submit_update(
        self,
        cid: str,
        round_id: int,
        parameters: list[list[float]],
        num_examples: int,
        metrics: dict[str, float],
        metadata: dict[str, Any] | None = None,
        signature: str | None = None,
        proof: dict[str, Any] | None = None,
        public_signals: list[str] | None = None,
        *,
        defer_aggregation: bool = False,
    ) -> bool:
        """Reserve under the lock, then perform all heavy validation and blocking I/O unlocked.

        A reservation prevents a duplicate client submission (or concurrent
        reuse of a nonce) from reaching storage or the chain twice.  The final
        commit checks the round again so a timeout cannot race a slow upload.
        """
        if not self._accepting_state_changes():
            return False
        rejection: tuple[str, str, str, str] | None = None
        submit_started = time.perf_counter()
        update_id = f"update_{cid}_{round_id}"
        nonce = (
            metadata.get("nonce")
            if isinstance(metadata, dict) and metadata.get("nonce")
            else f"nonce_{update_id}"
        )
        with self.lock:
            if cid not in self.registered_clients:
                logger.warning("Rejecting update from unknown client %s", cid)
                return False
            if round_id != self.current_round or not self._round_active:
                logger.warning(
                    "Stale or inactive update from %s: round %d (current %d, active %s)",
                    cid,
                    round_id,
                    self.current_round,
                    self._round_active,
                )
                return False
            if cid in self.pending_updates or cid in self._inflight_updates:
                logger.warning("Rejecting duplicate update from %s for round %d", cid, round_id)
                return False
            if nonce in self._inflight_nonces:
                rejection = (
                    update_id,
                    nonce,
                    metadata.get("artifact_hash", "sha256:rejected")
                    if isinstance(metadata, dict)
                    else "sha256:rejected",
                    "REUSED_NONCE",
                )
            else:
                self._inflight_updates.add(cid)
                self._inflight_nonces.add(nonce)
            expected_shape_ref = self.global_parameters

        if rejection:
            self._audit_rejection(update_id, cid, round_id, *rejection[1:])
            observability_metrics.inc("trustfl_updates_total", {"result": "rejected"})
            observability_metrics.observe(
                "trustfl_update_processing_seconds", time.perf_counter() - submit_started
            )
            return False

        committed = False
        authorization_stack = ExitStack()
        try:
            if not self._valid_update_parameters(
                parameters, num_examples, metrics, reference_parameters=expected_shape_ref
            ):
                logger.warning("Rejecting malformed update from %s", cid)
                return False

            if self.require_zkp:
                if self.zkp_verifier is None or not metadata or not public_signals or not proof:
                    logger.warning("Rejecting update from %s: missing mandatory ZKP", cid)
                    return False
                model_version = str(metadata.get("model_version", ""))
                expected_signals = [
                    field_from_text(cid),
                    field_from_text(os.getenv("FL_FEDERATION_ID", "fed-default")),
                    str(round_id),
                    field_from_text(model_version),
                    str(metadata.get("public_commitment", "")),
                ]
                zkp_started = time.perf_counter()
                result = self.zkp_verifier.verify(
                    proof=proof,
                    public_signals=public_signals,
                    expected_signals=expected_signals,
                )
                observability_metrics.observe(
                    "trustfl_zkp_verification_seconds",
                    time.perf_counter() - zkp_started,
                    {"result": "valid" if result.valid else "invalid"},
                )
                observability_metrics.inc(
                    "trustfl_zkp_verifications_total",
                    {"result": "valid" if result.valid else "invalid"},
                )
                if not result.valid:
                    logger.warning(
                        "Rejecting update from %s: proof verification failed (%s)",
                        cid,
                        result.reason,
                    )
                    return False

            verified = False
            signed_update = None
            if self.require_signatures:
                if not metadata or not signature:
                    logger.warning("Rejecting unsigned update from %s", cid)
                    return False
                try:
                    signed_update = SignedUpdate.from_dict(
                        {
                            "metadata": metadata,
                            "signature": signature,
                            "parameters": parameters,
                            "num_examples": num_examples,
                            "metrics": metrics,
                        }
                    )
                except (KeyError, TypeError, ValueError):
                    logger.warning("Rejecting malformed signed update from %s", cid)
                    return False
                # Do not consume the nonce until all later durable operations succeed.
                verification = self.update_verifier.verify(signed_update, cid, consume_nonce=False)
                if not verification.ok:
                    logger.warning("Rejected update from %s: %s", cid, verification.status.value)
                    self._audit_rejection(
                        update_id,
                        cid,
                        round_id,
                        nonce,
                        metadata.get("artifact_hash", "sha256:rejected"),
                        verification.status.value,
                    )
                    observability_metrics.inc("trustfl_updates_total", {"result": "rejected"})
                    observability_metrics.observe(
                        "trustfl_update_processing_seconds", time.perf_counter() - submit_started
                    )
                    return False
                verified = True

            if get_environment() == "production":
                if not self.persistence or not hasattr(self.persistence, "authorized_client"):
                    logger.error("Production update has no authoritative client store")
                    return False
                try:
                    authorization = authorization_stack.enter_context(
                        self.persistence.authorized_client(cid)
                    )
                except Exception:
                    logger.exception(
                        "Unable to verify current authorization state before processing update from %s",
                        cid,
                    )
                    return False
                if (
                    not authorization
                    or not authorization.active
                    or authorization.public_key_b64 != self._local_public_key(cid)
                ):
                    if authorization:
                        self._deactivate_local_identity(cid, authorization.lifecycle)
                    else:
                        self._deactivate_local_identity(cid, "REVOKED")
                    return False

            try:
                import hashlib

                artifact_data = canonical_artifact_bytes(parameters, num_examples, metrics)
                computed_artifact_hash = hashlib.sha256(artifact_data).hexdigest()
                stored_artifact = (
                    self.storage_client.save_artifact(
                        artifact_data, str(round_id), round_id, cid, update_id
                    )
                    if self.storage_client
                    else None
                )
                del artifact_data
                if stored_artifact:
                    artifact_hash = stored_artifact.sha256_hash
                elif metadata and metadata.get("artifact_hash"):
                    artifact_hash = metadata["artifact_hash"]
                else:
                    artifact_hash = computed_artifact_hash
                if (
                    metadata
                    and metadata.get("artifact_hash")
                    and stored_artifact
                    and metadata["artifact_hash"] != artifact_hash
                ):
                    raise ValueError("ARTIFACT_HASH_MISMATCH")

                outbox_status = "PROCESSING" if self.blockchain_client else "PENDING"
                if self.persistence:
                    events = [
                        {
                            "id": f"outbox_update_{update_id}",
                            "idempotency_key": f"update:{update_id}",
                            "event_type": "UPDATE_SUBMISSION",
                            "status": outbox_status,
                            "payload": {
                                "update_id": update_id,
                                "round_id": round_id,
                                "client_id": cid,
                                "artifact_hash": artifact_hash,
                                "nonce": nonce,
                            },
                        }
                    ]
                    if verified:
                        events.append(
                            {
                                "id": f"outbox_proof_{update_id}",
                                "idempotency_key": f"proof:{update_id}",
                                "event_type": "UPDATE_VERIFICATION",
                                "status": outbox_status,
                                "payload": {"update_id": update_id},
                            }
                        )
                    self.persistence.record_update(
                        update_id,
                        cid,
                        round_id,
                        stored_artifact.uri if stored_artifact else None,
                        artifact_hash,
                        num_examples,
                        metrics,
                        nonce,
                        verified=verified and not self.blockchain_client,
                        blockchain_events=events,
                    )
                if self.blockchain_client:
                    try:
                        self._run_chain_call(
                            "BLOCKCHAIN_SUBMIT_FAILED",
                            "submitUpdate",
                            self.blockchain_client.submit_update,
                            update_id,
                            round_id,
                            cid,
                            artifact_hash,
                            nonce,
                        )
                    except PermanentChainError as exc:
                        if self.persistence:
                            if hasattr(self.persistence, "mark_blockchain_failed"):
                                self.persistence.mark_blockchain_failed(
                                    f"outbox_update_{update_id}", str(exc)
                                )
                                if verified:
                                    self.persistence.mark_blockchain_failed(
                                        f"outbox_proof_{update_id}", str(exc)
                                    )
                            else:
                                self.persistence.mark_blockchain_retry(
                                    f"outbox_update_{update_id}", str(exc)
                                )
                        observability_metrics.inc(
                            "trustfl_updates_total", {"result": "permanent_chain_error"}
                        )
                        observability_metrics.observe(
                            "trustfl_update_processing_seconds",
                            time.perf_counter() - submit_started,
                        )
                        return False
                    except OSError as exc:
                        if self.persistence:
                            submitted_on_chain = self._is_update_submitted_or_pending(update_id)
                            if submitted_on_chain:
                                self.persistence.mark_blockchain_retry(
                                    f"outbox_update_{update_id}", str(exc)
                                )
                                if verified:
                                    self.persistence.mark_blockchain_retry(
                                        f"outbox_proof_{update_id}", str(exc)
                                    )
                            elif hasattr(self.persistence, "rollback_unsubmitted_update"):
                                self.persistence.rollback_unsubmitted_update(update_id)
                        raise
                    if self.persistence:
                        self.persistence.mark_blockchain_processed(f"outbox_update_{update_id}")
                    if verified:
                        try:
                            self._run_chain_call(
                                "BLOCKCHAIN_VERIFICATION_FAILED",
                                "markVerificationState",
                                self.blockchain_client.mark_verification_state,
                                update_id,
                                True,
                            )
                        except PermanentChainError as exc:
                            if self.persistence:
                                if hasattr(self.persistence, "mark_blockchain_failed"):
                                    self.persistence.mark_blockchain_failed(
                                        f"outbox_proof_{update_id}", str(exc)
                                    )
                                else:
                                    self.persistence.mark_blockchain_retry(
                                        f"outbox_proof_{update_id}", str(exc)
                                    )
                            observability_metrics.inc(
                                "trustfl_updates_total", {"result": "permanent_chain_error"}
                            )
                            observability_metrics.observe(
                                "trustfl_update_processing_seconds",
                                time.perf_counter() - submit_started,
                            )
                            return False
                        except OSError as exc:
                            if self.persistence:
                                self.persistence.mark_blockchain_retry(
                                    f"outbox_proof_{update_id}", str(exc)
                                )
                            raise
                        if self.persistence:
                            self.persistence.mark_blockchain_processed(f"outbox_proof_{update_id}")
                            if hasattr(self.persistence, "mark_update_verified"):
                                self.persistence.mark_update_verified(update_id)
            except OSError as exc:
                # Infrastructure problem (chain RPC, storage, DB). The update itself was
                # not judged invalid, so do NOT write a terminal rejection and do NOT
                # report acceptance: release the reservation and let the client resubmit.
                logger.warning(
                    "Transient failure handling update %s (%s); client may resubmit", update_id, exc
                )
                observability_metrics.inc("trustfl_updates_total", {"result": "transient_error"})
                observability_metrics.observe(
                    "trustfl_update_processing_seconds", time.perf_counter() - submit_started
                )
                return False
            except (TypeError, ValueError) as exc:
                reason = str(exc) if str(exc).isupper() else "DURABLE_WRITE_FAILED"
                self._audit_rejection(update_id, cid, round_id, nonce, "sha256:rejected", reason)
                return False

            if get_environment() == "production":
                committed, should_aggregate = self._commit_pending_update(
                    cid,
                    round_id,
                    nonce,
                    signed_update,
                    parameters,
                    num_examples,
                    metrics,
                    update_id,
                    stored_artifact.uri if stored_artifact else None,
                    artifact_hash,
                )
                authorization_stack.close()
            else:
                committed, should_aggregate = self._commit_pending_update(
                    cid,
                    round_id,
                    nonce,
                    signed_update,
                    parameters,
                    num_examples,
                    metrics,
                    update_id,
                    stored_artifact.uri if stored_artifact else None,
                    artifact_hash,
                )
            if not committed:
                return False
            observability_metrics.inc("trustfl_updates_total", {"result": "accepted"})
            observability_metrics.observe(
                "trustfl_update_processing_seconds", time.perf_counter() - submit_started
            )
            if should_aggregate:
                if defer_aggregation:
                    self._monitor_wakeup.set()
                else:
                    self._aggregate_round(timed_out=False)
            return True
        finally:
            try:
                authorization_stack.close()
            finally:
                if not committed:
                    with self.lock:
                        self._inflight_updates.discard(cid)
                        self._inflight_nonces.discard(nonce)

    def _commit_pending_update(
        self,
        cid: str,
        round_id: int,
        nonce: str,
        signed_update: SignedUpdate | None,
        parameters: list[list[float]],
        num_examples: int,
        metrics: dict[str, float],
        update_id: str,
        artifact_uri: str | None,
        artifact_hash: str,
    ) -> tuple[bool, bool]:
        with self.lock:
            if (
                self.current_round != round_id
                or not self._round_active
                or cid in self.pending_updates
            ):
                return False, False
            if signed_update and not self.update_verifier.consume_nonce(signed_update):
                return False, False
            self.pending_updates[cid] = {
                "client_id": cid,
                "parameters": parameters,
                "num_examples": num_examples,
                "metrics": metrics,
                "update_id": update_id,
                "artifact_uri": artifact_uri,
                "artifact_hash": artifact_hash,
            }
            self._inflight_updates.discard(cid)
            self._inflight_nonces.discard(nonce)
            self._save_recovery_locked()
            should_aggregate = (
                set(self.pending_updates.keys()) >= set(self.active_clients)
                and len(self.pending_updates) >= self.min_clients
            )
            return True, should_aggregate

    def _is_update_submitted_or_pending(self, update_id: str) -> bool:
        if not self.blockchain_client:
            return False
        try:
            if hasattr(
                self.blockchain_client, "has_pending_operation"
            ) and self.blockchain_client.has_pending_operation(
                "UpdateRegistry", "submitUpdate", "update", update_id
            ):
                return True
            if hasattr(self.blockchain_client, "is_update_submitted"):
                return bool(self.blockchain_client.is_update_submitted(update_id))
        except Exception:
            return True
        return False

    def _valid_update_parameters(
        self,
        parameters: Any,
        num_examples: Any,
        metrics: Any,
        reference_parameters: list[list[float]] | None = None,
    ) -> bool:
        """Validate untrusted numerical data before storage, chain, or aggregation I/O."""
        if (
            not isinstance(num_examples, int)
            or isinstance(num_examples, bool)
            or not 0 < num_examples <= MAX_NUM_EXAMPLES
        ):
            return False
        if (
            not isinstance(parameters, list)
            or not parameters
            or any(not isinstance(layer, list) for layer in parameters)
        ):
            return False
        if any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            for layer in parameters
            for value in layer
        ):
            return False
        if not isinstance(metrics, dict) or any(
            not isinstance(v, (int, float)) or not math.isfinite(v) for v in metrics.values()
        ):
            return False
        # Once a global model exists every submitted layer must match it exactly.
        ref = self.global_parameters if reference_parameters is None else reference_parameters
        if ref and (
            len(parameters) != len(ref)
            or any(
                len(layer) != len(expected) for layer, expected in zip(parameters, ref, strict=True)
            )
        ):
            return False
        return True

    @staticmethod
    def _chain_call_with_retry(
        label: str,
        fn: Any,
        *args: Any,
        permanent_check: Any = None,
        error_text_fn: Any = None,
        on_permanent: Any = None,
    ) -> None:
        """Run an idempotent chain call, retrying transient errors with bounded backoff.

        Permanent errors (deterministic reverts) are retried at most once to
        tolerate a brief state race, then raised as PermanentChainError so the
        caller stops retrying automatically.
        """
        delay = CHAIN_CALL_RETRY_BASE_SECONDS
        permanent_failures = 0
        last_err = label
        for attempt in range(1, CHAIN_CALL_MAX_RETRIES + 1):
            permanent_to_raise: PermanentChainError | None = None
            try:
                if fn(*args):
                    return
                err_text = error_text_fn() if callable(error_text_fn) else label
                last_err = str(err_text or label)
                if callable(permanent_check) and permanent_check(RuntimeError(last_err)):
                    permanent_failures += 1
                    if permanent_failures >= 2:
                        permanent_to_raise = PermanentChainError(f"{label}: {last_err}")
            except PermanentChainError as exc:
                last_err = str(exc)
                permanent_failures += 1
                if permanent_failures >= 2:
                    permanent_to_raise = exc
            except OSError as exc:
                last_err = str(exc) or label
                if callable(permanent_check) and permanent_check(exc):
                    permanent_failures += 1
                    if permanent_failures >= 2:
                        permanent_to_raise = PermanentChainError(f"{label}: {last_err}")
                        permanent_to_raise.__cause__ = exc
            if permanent_to_raise is not None:
                if callable(on_permanent):
                    on_permanent(last_err)
                raise permanent_to_raise
            if attempt < CHAIN_CALL_MAX_RETRIES:
                time.sleep(delay)
                delay = min(delay * 2, 30.0)
        raise OSError(label)

    def _audit_rejection(
        self, update_id: str, cid: str, round_id: int, nonce: str, artifact_hash: str, reason: str
    ) -> None:
        """Record a verified rejection without retaining model payloads.

        The registry requires Submitted -> Rejected, so submission precedes
        the state transition and both client methods are idempotent.
        """
        if self.blockchain_client:
            if self.blockchain_client.submit_update(update_id, round_id, cid, artifact_hash, nonce):
                self.blockchain_client.mark_verification_state(update_id, False, reason)
        if self.persistence:
            self.persistence.record_rejection(
                update_id, cid, round_id, nonce, artifact_hash, reason
            )

    def _save_recovery_locked(self) -> None:
        if self.persistence and self.current_round > 0:
            # Avoid duplicating large weight arrays into Postgres recovery_state when
            # the external artifact store already persists them durably.
            use_external_artifacts = self.storage_client is not None
            compact_pending: dict[str, Any] = {}
            for p_cid, p_entry in self.pending_updates.items():
                if use_external_artifacts and p_entry.get("artifact_uri"):
                    compact_pending[p_cid] = {k: v for k, v in p_entry.items() if k != "parameters"}
                else:
                    compact_pending[p_cid] = p_entry

            pending_commit_payload = None
            if self._pending_commit is not None:
                pending_commit_payload = {
                    k: v
                    for k, v in self._pending_commit.items()
                    if not (
                        use_external_artifacts
                        and self._pending_commit.get("artifact_saved")
                        and k == "parameters"
                    )
                }
                pending_commit_payload["aggregated_uids"] = sorted(
                    self._pending_commit.get("aggregated_uids", set())
                )

            include_global = not (
                use_external_artifacts and self._global_model_version != INITIAL_MODEL_VERSION
            )
            self.persistence.save_recovery_state(
                self.current_round,
                {
                    "global_parameters": self.global_parameters if include_global else [],
                    "pending_updates": compact_pending,
                    "verifier": self.update_verifier.snapshot_state(),
                    "finalization": {
                        "pending": self._finalization_pending,
                        "attempts": self._finalization_attempts,
                        "next_retry_at": self._next_finalization_retry,
                        "terminal_error": self._terminal_error,
                    },
                    "pending_commit": pending_commit_payload,
                },
            )

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    def get_status(self, detailed: bool = True) -> dict[str, Any]:
        with self.lock:
            if not detailed:
                return {"status": self._status_label()}
            return {
                "status": self._status_label(),
                "current_round": self.current_round,
                "num_rounds": self.num_rounds,
                "active_clients": list(self.active_clients),
                "round_history": list(self.round_history),
                "finalization": {
                    "pending": self._finalization_pending,
                    "attempts": self._finalization_attempts,
                    "next_retry_at": self._next_finalization_retry,
                    "terminal_error": self._terminal_error,
                },
            }

    def verify_request_proof(
        self,
        cid: str,
        method: str,
        path: str,
        timestamp: str,
        nonce: str,
        signature: str,
        body: bytes = b"",
    ) -> bool:
        """Authenticate a request as a registered client, including replay protection."""
        try:
            ts = int(timestamp)
        except (TypeError, ValueError):
            return False
        now = time.time()
        if not cid or not nonce or abs(now - ts) > 60:
            return False

        message = build_request_signature_payload(
            method, path, timestamp, nonce, body_sha256_hex(body)
        )
        if get_environment() == "production":
            if not self.persistence or not hasattr(self.persistence, "authorized_client"):
                logger.error("Production request authorization has no authoritative client store")
                return False
            try:
                with self.persistence.authorized_client(cid) as authorization:
                    if not authorization:
                        self._deactivate_local_identity(cid, "REVOKED")
                        return False
                    if not authorization.active:
                        self._deactivate_local_identity(cid, authorization.lifecycle)
                        return False
                    if self._local_public_key(cid) != authorization.public_key_b64:
                        self._deactivate_local_identity(cid, "PENDING")
                        return False
                    return self._verify_request_signature(
                        cid,
                        authorization.public_key_b64,
                        message,
                        nonce,
                        signature,
                        now,
                        authorization.consume_nonce,
                    )
            except Exception:
                logger.exception("Unable to verify current authorization state for client %s", cid)
                return False

        with self.lock:
            info = self.registered_clients.get(cid)
            if not info or info.get("lifecycle") != "ACTIVE" or not info.get("pubkey"):
                return False
            public_key_b64 = info["pubkey"]
        return self._verify_request_signature(cid, public_key_b64, message, nonce, signature, now)

    def _local_public_key(self, cid: str) -> str | None:
        with self.lock:
            info = self.registered_clients.get(cid)
            return info.get("pubkey") if info else None

    def _deactivate_local_identity(self, cid: str, lifecycle: str) -> None:
        with self.lock:
            info = self.registered_clients.get(cid)
            if not info:
                return
            info["lifecycle"] = lifecycle
            info["status"] = "OFFLINE"
            self.key_registry.unregister(cid)
            self.pending_updates.pop(cid, None)

    def _verify_request_signature(
        self,
        cid: str,
        public_key_b64: str,
        message: bytes,
        nonce: str,
        signature: str,
        now: float,
        consume_nonce=None,
    ) -> bool:
        with self.lock:
            info = self.registered_clients.get(cid)
            if (
                not info
                or info.get("lifecycle") != "ACTIVE"
                or info.get("pubkey") != public_key_b64
            ):
                return False
            if not _verify_public_key_signature(public_key_b64, message, signature):
                return False
            return self._consume_authentication_nonce(cid, nonce, now, consume_nonce)

    def verify_registration_proof(
        self, cid: str, public_key_b64: str, nonce: str, signature: str
    ) -> bool:
        """Verify proof of possession against the live API enrollment record."""
        if not cid or not public_key_b64 or not nonce or not signature:
            return False
        message = _wire_message("trustfl-registration-v1", cid, public_key_b64, nonce)
        # S2: Verify proof of possession (signature) BEFORE touching enrollment state
        # so an unauthenticated or forged /register request can never evict an active client.
        if not _verify_public_key_signature(public_key_b64, message, signature):
            return False
        now = time.time()
        if get_environment() == "production":
            if not self.persistence or not hasattr(self.persistence, "authorized_client"):
                logger.error("Production registration has no authoritative client store")
                return False
            try:
                with self.persistence.authorized_client(cid) as authorization:
                    if not authorization:
                        self._deactivate_local_identity(cid, "REVOKED")
                        return False
                    if not authorization.active:
                        self._deactivate_local_identity(cid, authorization.lifecycle)
                        return False
                    if not hmac.compare_digest(authorization.public_key_b64, public_key_b64):
                        logger.warning(
                            "Registration public key mismatch for client %s; ignoring without evicting",
                            cid,
                        )
                        return False
                    return self._verify_registration_signature(
                        cid,
                        public_key_b64,
                        message,
                        nonce,
                        signature,
                        now,
                        authorization.consume_nonce,
                    )
            except Exception:
                logger.exception("Unable to verify enrollment state for client %s", cid)
                return False
        return self._verify_registration_signature(
            cid, public_key_b64, message, nonce, signature, now
        )

    def _verify_registration_signature(
        self,
        cid: str,
        public_key_b64: str,
        message: bytes,
        nonce: str,
        signature: str,
        now: float,
        consume_nonce=None,
    ) -> bool:
        with self.lock:
            if not _verify_public_key_signature(public_key_b64, message, signature):
                return False
            return self._consume_authentication_nonce(cid, nonce, now, consume_nonce)

    def _consume_authentication_nonce(
        self,
        cid: str,
        nonce: str,
        now: float,
        consume_nonce=None,
    ) -> bool:
        if get_environment() == "production":
            if not callable(consume_nonce):
                logger.error("Production authorization has no persistent replay store")
                return False
            try:
                return bool(
                    consume_nonce(
                        nonce,
                        datetime.fromtimestamp(now + 120, UTC),
                    )
                )
            except Exception:
                logger.exception("Unable to persist an authorization nonce for client %s", cid)
                return False

        expiry = self._request_nonces.get(nonce)
        if expiry and expiry > now:
            return False
        self._request_nonces[nonce] = now + 120
        stale = [value for value, until in self._request_nonces.items() if until <= now]
        for value in stale:
            del self._request_nonces[value]
        return True

    # ------------------------------------------------------------------
    # Monitor (called by background thread — acquires lock internally)
    # ------------------------------------------------------------------

    def monitor_tick(self) -> None:
        """Called periodically. Evicts dead clients; triggers aggregation & recovery."""
        if not self._lease_active.is_set():
            return
        self._process_blockchain_outbox()
        pending_start: tuple[int, str] | None = None
        aggregate_ready = False
        aggregate_timeout = False
        retry_finalize = False
        with self.lock:
            now = time.time()
            # Evict clients that have missed heartbeats
            for cid, info in self.registered_clients.items():
                if (
                    info["status"] != "OFFLINE"
                    and now - info["last_heartbeat"] > self.heartbeat_timeout_seconds
                ):
                    info["status"] = "OFFLINE"
                    logger.warning("Client %s marked OFFLINE (heartbeat timeout)", cid)

            if self._pending_round_start is not None and not self._round_active:
                pending_start = self._pending_round_start
            else:
                aggregate_ready = (
                    0 < self.current_round <= self.num_rounds
                    and self._round_active
                    and not self._aggregation_in_progress
                    and not self._finalization_pending
                    and not self._inflight_updates
                    and len(self.pending_updates) >= self.min_clients
                    and set(self.pending_updates.keys()) >= set(self.active_clients)
                )

            # Do not turn a valid update that is already being durably processed
            # into a quorum failure merely because that I/O crossed the round
            # deadline.  submit_update reserves the client before storage and
            # blockchain work and commits it to pending_updates only afterwards.
            # Without this guard, the monitor can aggregate the earlier clients,
            # fail the round, and reject the reserved update as stale.
            round_deadline_reached = (
                not aggregate_ready
                and self.current_round > 0
                and self.current_round <= self.num_rounds
                and self._round_active
                and self.round_start_time is not None
                and (
                    now - self.round_start_time > self.round_timeout_seconds
                    or (
                        len(self.active_clients) < self.min_clients
                        and len(self.pending_updates) >= len(self.active_clients)
                    )
                )
            )
            training_clients = [
                cid
                for cid, info in self.registered_clients.items()
                if info.get("lifecycle") == "ACTIVE"
                and info.get("status") == "TRAINING"
                and now - float(info.get("training_started_at", now)) < MAX_TRAINING_LEASE_SECONDS
            ]
            if round_deadline_reached and (self._inflight_updates or training_clients):
                logger.info(
                    "Round %d deadline reached with %d update(s) in durable processing and "
                    "%d client(s) actively training; deferring timeout aggregation",
                    self.current_round,
                    len(self._inflight_updates),
                    len(training_clients),
                )
            elif round_deadline_reached:
                logger.warning(
                    "Round %d timed out after %.1f s",
                    self.current_round,
                    now - self.round_start_time,
                )
                aggregate_timeout = True
            elif self._finalization_pending and (
                self._next_finalization_retry is None or now >= self._next_finalization_retry
            ):
                # Aggregation already succeeded; only reconcile its durable
                # finalization.  Do not create a second history record.
                retry_finalize = True

        if pending_start is not None:
            rnd, ver = pending_start
            if self._start_round_durable(rnd, ver):
                with self.lock:
                    if self._pending_round_start == pending_start and self.current_round == rnd:
                        self._pending_round_start = None
                        self._round_active = True
                        self.round_start_time = time.time()
        elif aggregate_ready:
            self._aggregate_round(timed_out=False)
        elif aggregate_timeout:
            self._aggregate_round(timed_out=True)
        elif retry_finalize:
            self._retry_finalization()

    def _process_blockchain_outbox(self) -> None:
        if not self.persistence or not self.blockchain_client:
            return

        event_attempts: dict[str, int] = {}
        try:
            # Capture attempt counts when persistence exposes pending rows.
            if hasattr(self.persistence, "pending_blockchain_events"):
                for pending in self.persistence.pending_blockchain_events(limit=100):
                    event_attempts[str(pending.get("id", ""))] = int(pending.get("attempts", 0))
        except Exception:
            pass

        fn_map = {
            "UPDATE_SUBMISSION": "submitUpdate",
            "UPDATE_VERIFICATION": "markVerificationState",
            "ROUND_COMMIT": "finalizeRound",
        }

        def submit(event_type: str, payload: dict) -> bool:
            fn_name = fn_map.get(event_type, event_type)
            try:
                if event_type == "UPDATE_SUBMISSION":
                    ok = self.blockchain_client.submit_update(
                        payload["update_id"],
                        payload["round_id"],
                        payload["client_id"],
                        payload["artifact_hash"],
                        payload["nonce"],
                    )
                elif event_type == "UPDATE_VERIFICATION":
                    ok = self.blockchain_client.mark_verification_state(payload["update_id"], True)
                elif event_type == "ROUND_COMMIT":
                    ok = self.blockchain_client.finalize_round(
                        payload["round_id"],
                        payload["model_version"],
                        payload.get("merkle_root", ""),
                    )
                else:
                    raise ValueError(f"unknown blockchain outbox event {event_type}")
            except PermanentChainError as exc:
                self._record_chain_permanent_failure(fn_name, str(exc))
                raise
            if not ok and getattr(self.blockchain_client, "last_error_permanent", False):
                err_text = getattr(self.blockchain_client, "last_error", None) or f"{fn_name} reverted"
                event_id = (
                    f"outbox_update_{payload.get('update_id')}"
                    if event_type == "UPDATE_SUBMISSION"
                    else f"outbox_proof_{payload.get('update_id')}"
                    if event_type == "UPDATE_VERIFICATION"
                    else f"round:{payload.get('round_id')}:commit:{payload.get('model_version')}"
                )
                prior_attempts = event_attempts.get(event_id, 0)
                if prior_attempts >= 1:
                    self._record_chain_permanent_failure(fn_name, err_text)
                    raise PermanentChainError(err_text)
                raise OSError(err_text)
            return ok

        self.persistence.process_blockchain_outbox(submit)

    # ------------------------------------------------------------------
    # Internal (must be called while holding self.lock)
    # ------------------------------------------------------------------

    def _aggregate_round(self, timed_out: bool = False) -> None:
        """Snapshot under lock, aggregate/chain-finalize unlocked, then commit."""
        with self.lock:
            if (
                self._aggregation_in_progress
                or self._finalization_pending
                or not (0 < self.current_round <= self.num_rounds)
            ):
                return
            self._aggregation_in_progress = True
            self._round_active = False
            round_id = self.current_round
            updates = list(self.pending_updates.values())
            ref_params = self.global_parameters
        if self.persistence:
            self.persistence.transition_round(
                round_id,
                {"ACTIVE", "COLLECTING", "VALIDATING"},
                "VALIDATING",
            )
            self.persistence.transition_round(round_id, {"VALIDATING"}, "AGGREGATING")
        try:
            if len(updates) < self.min_clients:
                if self.persistence:
                    self.persistence.fail_round(round_id)
                with self.lock:
                    if self.current_round == round_id:
                        record = {
                            "round": round_id,
                            "num_successful_clients": len(updates),
                            "timed_out": timed_out,
                            "status": "FAILED",
                            "metrics": _avg_metrics([u["metrics"] for u in updates]),
                        }
                        self.pending_updates.clear()
                        if len(self.active_clients) < self.min_clients:
                            self._abort_locked(
                                f"Quorum lost in round {round_id}: "
                                f"{len(self.active_clients)} active clients"
                                f" < {self.min_clients} required",
                                record=record,
                            )
                            return
                        self._advance_round_locked(
                            finalize=False,
                            record=record,
                        )
                return
            # Sort updates by client_id to make FedAvg order-independent (floating-point
            # summation is not associative). This ensures reproducible results regardless of
            # client submission order.
            updates.sort(key=lambda u: u.get("client_id", u.get("update_id", "")))
            # S3: Validate shapes across all pending updates before aggregation;
            # quarantine offending updates instead of wedging the round.
            import numpy as np

            expected_shapes: list[tuple[int, ...]] | None = None
            if ref_params:
                expected_shapes = [np.asarray(layer).shape for layer in ref_params]
            valid_updates: list[dict[str, Any]] = []
            for upd in updates:
                cid = str(upd.get("client_id", upd.get("update_id", "unknown")))
                params = upd.get("parameters")
                if not isinstance(params, list):
                    self.quarantined_updates[cid] = {
                        "round": round_id,
                        "reason": "invalid_parameters_type",
                    }
                    logger.warning(
                        "Quarantined update from %s in round %d: parameters not a list",
                        cid,
                        round_id,
                    )
                    continue
                try:
                    shapes = [np.asarray(layer).shape for layer in params]
                except Exception:
                    self.quarantined_updates[cid] = {
                        "round": round_id,
                        "reason": "unreadable_parameter_shapes",
                    }
                    logger.warning(
                        "Quarantined update from %s in round %d: unreadable shapes", cid, round_id
                    )
                    continue
                if expected_shapes is None:
                    expected_shapes = shapes
                if shapes != expected_shapes:
                    self.quarantined_updates[cid] = {
                        "round": round_id,
                        "reason": f"shape_mismatch: expected {expected_shapes}, got {shapes}",
                    }
                    logger.warning(
                        "Quarantined update from %s in round %d: shape mismatch (%s != %s)",
                        cid,
                        round_id,
                        shapes,
                        expected_shapes,
                    )
                    continue
                valid_updates.append(upd)
            updates = valid_updates
            if len(updates) < self.min_clients:
                if self.persistence:
                    self.persistence.fail_round(round_id)
                with self.lock:
                    if self.current_round == round_id:
                        record = {
                            "round": round_id,
                            "num_successful_clients": len(updates),
                            "timed_out": timed_out,
                            "status": "FAILED",
                            "reason": "quorum_lost_after_shape_validation",
                            "metrics": _avg_metrics([u["metrics"] for u in updates]),
                        }
                        self.pending_updates.clear()
                        self._advance_round_locked(finalize=False, record=record)
                return
            from apps.coordinator.aggregation import aggregate_robust, evaluate_aggregate_gate
            from packages.crypto.trustfl_crypto.merkle import MerkleTree, normalize_artifact_hash

            parameters = aggregate_robust(
                updates,
                ref_params,
                method=os.getenv("TRUSTFL_AGGREGATION_METHOD", "fedavg"),
                clip_norm=float(os.getenv("TRUSTFL_CLIP_NORM", "10.0")),
            )
            losses = [
                float(u["metrics"]["val_loss"])
                for u in updates
                if isinstance(u.get("metrics"), dict) and isinstance(u["metrics"].get("val_loss"), (int, float))
            ]
            candidate_loss = float(sorted(losses)[len(losses) // 2]) if losses else None
            baseline_loss = getattr(self, "_last_eval_loss", None)
            if not evaluate_aggregate_gate(
                baseline_loss,
                candidate_loss,
                max_degradation=float(os.getenv("TRUSTFL_EVAL_GATE_MAX_DEGRADATION", "0.25")),
            ):
                logger.warning(
                    "Round %s rejected by eval gate (baseline_loss=%s, candidate_loss=%s)",
                    round_id,
                    baseline_loss,
                    candidate_loss,
                )
                if self.persistence:
                    self.persistence.fail_round(round_id)
                with self.lock:
                    if self.current_round == round_id:
                        record = {
                            "round": round_id,
                            "num_successful_clients": len(updates),
                            "timed_out": timed_out,
                            "status": "FAILED",
                            "reason": "eval_gate_rejected",
                            "metrics": _avg_metrics([u["metrics"] for u in updates]),
                        }
                        # Same path as a quorum failure: the rejected aggregate is never published,
                        # the previous global model stays, and the federation moves on.
                        self.pending_updates.clear()
                        self._advance_round_locked(finalize=False, record=record)
                return
            if candidate_loss is not None:
                self._last_eval_loss = candidate_loss
            model_version = hash_parameters(parameters)
            update_hashes: list[str] = []
            for u in updates:
                try:
                    update_hashes.append(normalize_artifact_hash(u.get("artifact_hash")))
                except ValueError as exc:
                    raise ValueError(
                        f"Update {u.get('update_id') or u.get('client_id')} has an invalid artifact_hash: {exc}"
                    ) from exc
            merkle_root = MerkleTree(update_hashes).root_hex
            coord_sig: str | None = None
            coord_pub: str | None = None
            signer = getattr(self, "signer", None)
            if signer is not None:
                from packages.crypto.trustfl_crypto.merkle import build_round_commitment_bytes

                fed_id = getattr(self.persistence, "federation_id", None) or os.getenv(
                    "FEDERATION_ID", "fed-default"
                )
                commitment = build_round_commitment_bytes(
                    fed_id, round_id, merkle_root, model_version
                )
                coord_sig = signer.sign(commitment)
                coord_pub = signer.public_key_b64
            elif is_production_like():
                logger.error("Refusing to finalize round %s in production without signer", round_id)
                if self.persistence:
                    self.persistence.fail_round(round_id)
                with self.lock:
                    if self.current_round == round_id:
                        self.pending_updates.clear()
                        self._advance_round_locked(
                            finalize=False,
                            record={
                                "round": round_id,
                                "num_successful_clients": len(updates),
                                "timed_out": timed_out,
                                "status": "FAILED",
                                "reason": "coordinator_signer_missing",
                                "metrics": _avg_metrics([u["metrics"] for u in updates]),
                            },
                        )
                return
            else:
                logger.warning(
                    "No coordinator signer configured in development; storing null signature for round %s",
                    round_id,
                )
            if self.persistence:
                self.persistence.transition_round(round_id, {"AGGREGATING"}, "COMMITTING")
            commit_state: dict[str, Any] = {
                "round_id": round_id,
                "parameters": parameters,
                "merkle_root": merkle_root,
                "merkle_leaves": sorted(update_hashes),
                "coordinator_signature": coord_sig,
                "coordinator_public_key": coord_pub,
                "model_version": model_version,
                "update_ids": [u["update_id"] for u in updates if u.get("update_id")],
                "artifact_saved": False,
                "aggregated_uids": set(),
                "completed_recorded": False,
                "finalized": False,
            }
            with self.lock:
                if self.current_round != round_id:
                    return
                self.global_parameters = parameters
                self._global_model_version = model_version
                self._pending_commit = commit_state
                self.round_history.append(
                    {
                        "round": round_id,
                        "num_successful_clients": len(updates),
                        "timed_out": timed_out,
                        "metrics": _avg_metrics([u["metrics"] for u in updates]),
                    }
                )
            del updates
            self._commit_round_progress(commit_state)
        except Exception as exc:
            logger.exception("Round %d aggregation failed unexpectedly: %s", round_id, exc)
            with self.lock:
                if self.current_round == round_id and self._pending_commit is not None:
                    self._schedule_finalization_retry_locked()
        finally:
            with self.lock:
                self._aggregation_in_progress = False

    def _schedule_finalization_retry_locked(self) -> None:
        self.round_start_time = None
        self._finalization_attempts += 1
        self._finalization_pending = self._finalization_attempts < FINALIZE_MAX_RETRIES
        self._next_finalization_retry = time.time() + FINALIZE_RETRY_BASE_SECONDS * (
            2 ** (self._finalization_attempts - 1)
        )
        self._terminal_error = (
            None if self._finalization_pending else "blockchain finalization retry budget exhausted"
        )
        self._save_recovery_locked()

    def _commit_round_progress(self, commit_state: dict[str, Any]) -> bool:
        """Persist artifact, record aggregations, finalize round, and start next round."""
        round_id = int(commit_state["round_id"])
        parameters = commit_state["parameters"]
        model_version = str(commit_state["model_version"])

        if not commit_state.get("artifact_saved"):
            if self.storage_client:
                try:
                    artifact_bytes = json.dumps(parameters, separators=(",", ":")).encode()
                    try:
                        global_artifact = self.storage_client.save_artifact(
                            artifact_bytes,
                            model_version,
                            round_id,
                            None,
                            None,
                        )
                    finally:
                        del artifact_bytes
                        gc.collect()
                except OSError as exc:
                    logger.warning(
                        "Global model artifact upload failed for round %d (%s); will retry",
                        round_id,
                        exc,
                    )
                    with self.lock:
                        if self.current_round == round_id:
                            self._schedule_finalization_retry_locked()
                    return False
                if self.persistence:
                    self.persistence.record_global_model(
                        round_id,
                        global_artifact.uri,
                        global_artifact.sha256_hash,
                        model_version,
                    )
            commit_state["artifact_saved"] = True

        aggregated_uids: set[str] = commit_state.setdefault("aggregated_uids", set())
        for uid in commit_state.get("update_ids", []):
            if uid in aggregated_uids:
                continue
            if self.blockchain_client:
                try:
                    self._run_chain_call(
                        "BLOCKCHAIN_AGGREGATION_FAILED",
                        "recordAggregation",
                        self.blockchain_client.record_aggregation,
                        uid,
                    )
                except PermanentChainError as exc:
                    with self.lock:
                        if self.current_round == round_id:
                            self._finalization_pending = False
                            self._terminal_error = f"permanent chain failure: {exc}"
                            self._save_recovery_locked()
                    if self.persistence:
                        self.persistence.transition_round(
                            round_id,
                            {"COMMITTING", "COMPLETED"},
                            "RECOVERY_REQUIRED",
                            {"reason": "BLOCKCHAIN_PERMANENT_FAILURE", "error": str(exc)[:256]},
                        )
                    return False
                except OSError as exc:
                    logger.warning(
                        "Recording aggregation for %s in round %d failed (%s); will retry",
                        uid,
                        round_id,
                        exc,
                    )
                    with self.lock:
                        if self.current_round == round_id:
                            self._schedule_finalization_retry_locked()
                    return False
            if self.persistence and hasattr(self.persistence, "record_aggregation"):
                self.persistence.record_aggregation(uid)
            aggregated_uids.add(uid)

        if not commit_state.get("completed_recorded"):
            if self.persistence and hasattr(self.persistence, "complete_round"):
                self.persistence.complete_round(round_id)
            commit_state["completed_recorded"] = True

        if not commit_state.get("finalized"):
            event_key = f"round:{round_id}:commit:{model_version}"
            if self.persistence and self.blockchain_client:
                self.persistence.enqueue_blockchain_event(
                    "ROUND_COMMIT",
                    event_key,
                    {
                        "round_id": round_id,
                        "model_version": model_version,
                        "merkle_root": commit_state.get("merkle_root") or "",
                    },
                    status="PROCESSING",
                )
            permanent_finalize_err: str | None = None
            try:
                finalized = not self.blockchain_client or self.blockchain_client.finalize_round(
                    round_id, model_version, commit_state.get("merkle_root") or ""
                )
                if (
                    not finalized
                    and self.blockchain_client
                    and getattr(self.blockchain_client, "last_error_permanent", False)
                ):
                    permanent_finalize_err = (
                        getattr(self.blockchain_client, "last_error", None)
                        or "finalize_round reverted"
                    )
            except PermanentChainError as exc:
                permanent_finalize_err = str(exc)
                finalized = False
            except OSError as exc:
                logger.warning(
                    "Blockchain finalize_round(%d) failed (%s); will retry", round_id, exc
                )
                finalized = False
            if permanent_finalize_err is not None:
                prior_perm = int(commit_state.get("permanent_finalize_failures", 0)) + 1
                commit_state["permanent_finalize_failures"] = prior_perm
                if prior_perm >= 2:
                    self._record_chain_permanent_failure("finalizeRound", permanent_finalize_err)
                    if self.persistence and self.blockchain_client:
                        if hasattr(self.persistence, "mark_blockchain_failed"):
                            self.persistence.mark_blockchain_failed(
                                event_key, permanent_finalize_err
                            )
                        else:
                            self.persistence.mark_blockchain_retry(
                                event_key, permanent_finalize_err
                            )
                        self.persistence.transition_round(
                            round_id,
                            {"COMMITTING", "COMPLETED"},
                            "RECOVERY_REQUIRED",
                            {
                                "reason": "BLOCKCHAIN_PERMANENT_FAILURE",
                                "error": permanent_finalize_err[:256],
                            },
                        )
                    with self.lock:
                        if self.current_round == round_id:
                            self._finalization_pending = False
                            self._terminal_error = (
                                f"permanent chain failure: {permanent_finalize_err}"
                            )
                            self._save_recovery_locked()
                    return False
            if not finalized:
                if self.persistence and self.blockchain_client:
                    self.persistence.mark_blockchain_retry(event_key, "finalize_round failed")
                with self.lock:
                    if self.current_round == round_id:
                        self._schedule_finalization_retry_locked()
                return False
            commit_state["finalized"] = True
            if self.persistence and self.blockchain_client:
                self.persistence.mark_blockchain_processed(event_key)
            if self.persistence:
                self.persistence.finalize_round(
                    round_id,
                    merkle_root=commit_state.get("merkle_root"),
                    merkle_leaves=commit_state.get("merkle_leaves"),
                    coordinator_signature=commit_state.get("coordinator_signature"),
                    coordinator_public_key=commit_state.get("coordinator_public_key"),
                )

        with self.lock:
            if self.current_round != round_id:
                return True
            self._finalization_pending = False
            self._finalization_attempts = 0
            self._next_finalization_retry = None
            self._terminal_error = None
            if round_id >= self.num_rounds:
                self.pending_updates.clear()
                self._pending_commit = None
                self.current_round += 1
                self._round_active = False
                self._done_event.set()
                self._save_recovery_locked()
                return True
            next_round = round_id + 1
            next_model_version = (
                self._global_model_version if self.global_parameters else INITIAL_MODEL_VERSION
            )

        if not self._start_round_durable(next_round, next_model_version):
            with self.lock:
                if self.current_round == round_id:
                    self._schedule_finalization_retry_locked()
            return False

        with self.lock:
            self.pending_updates.clear()
            self._pending_commit = None
            self.current_round = next_round
            self.round_start_time = time.time()
            if self.require_signatures:
                self.update_verifier.set_round(self.current_round, {next_model_version})
            self._round_active = True
            self._save_recovery_locked()
        return True

    def _retry_finalization(self) -> None:
        """Retry a previously aggregated finalization/commit without holding state lock."""
        with self.lock:
            if not self._finalization_pending or self._aggregation_in_progress:
                return
            self._aggregation_in_progress = True
            round_id = self.current_round
            model_version = (
                self._global_model_version
                if self.global_parameters
                else hash_parameters(self.global_parameters)
            )
            commit_state = self._pending_commit
            if commit_state is None:
                commit_state = {
                    "round_id": round_id,
                    "parameters": self.global_parameters,
                    "model_version": model_version,
                    "update_ids": [],
                    "artifact_saved": True,
                    "aggregated_uids": set(),
                    "completed_recorded": True,
                    "finalized": False,
                }
                self._pending_commit = commit_state
        try:
            self._commit_round_progress(commit_state)
        finally:
            with self.lock:
                self._aggregation_in_progress = False

    def _start_next_round_if_ready_locked(self) -> None:
        """Start round 1 when enough clients have registered."""
        if self.current_round == 0 and len(self.active_clients) >= self.min_clients:
            self.current_round = 1
            self.round_start_time = time.time()
            if self.require_signatures:
                self.update_verifier.set_round(self.current_round, set(INITIAL_MODEL_VERSIONS))

            logger.info("Round 1 started with %d clients", len(self.active_clients))

    def _start_round_durable(self, round_id: int, model_version: str) -> bool:
        """Persist the round before external blockchain side effects."""
        if self.persistence:
            try:
                self.persistence.start_round(round_id, model_version)
            except (OSError, ValueError) as exc:
                logger.error("Unable to persist round %d start: %s", round_id, exc)
                return False
        if self.blockchain_client:
            try:
                self._run_chain_call(
                    f"BLOCKCHAIN_ROUND_{round_id}_CREATE_FAILED",
                    "createRound",
                    self.blockchain_client.create_round,
                    round_id,
                    model_version,
                )
            except (PermanentChainError, OSError) as exc:
                logger.error("Blockchain round %d creation failed: %s", round_id, exc)
                if self.persistence:
                    self.persistence.transition_round(
                        round_id,
                        {"COLLECTING"},
                        "RECOVERY_REQUIRED",
                        {"reason": "BLOCKCHAIN_ROUND_CREATE_FAILED", "error": str(exc)[:256]},
                    )
                return False
            try:
                self._run_chain_call(
                    f"BLOCKCHAIN_ROUND_{round_id}_ACTIVATE_FAILED",
                    "activateRound",
                    self.blockchain_client.activate_round,
                    round_id,
                )
            except (PermanentChainError, OSError) as exc:
                logger.error("Blockchain round %d activation failed: %s", round_id, exc)
                if self.persistence:
                    self.persistence.transition_round(
                        round_id,
                        {"COLLECTING"},
                        "RECOVERY_REQUIRED",
                        {"reason": "BLOCKCHAIN_ROUND_ACTIVATE_FAILED", "error": str(exc)[:256]},
                    )
                return False
            if self.persistence:
                try:
                    self.persistence.start_round(round_id, model_version)
                except (OSError, ValueError):
                    pass
        return True

    def _abort_locked(
        self,
        reason: str,
        record: dict[str, object] | None = None,
    ) -> None:
        """Abort the federation cleanly and unblock waiters."""
        self.aborted = True
        self.abort_reason = reason
        self._round_active = False
        if record is not None:
            self.round_history.append(record)
        self.pending_updates.clear()
        self._aggregation_in_progress = False
        self._done_event.set()
        logger.error("Federation aborted: %s", reason)

    def _advance_round_locked(
        self,
        finalize: bool = True,
        record: dict[str, object] | None = None,
    ) -> None:
        """Advance to the next round after commit/abort; must be called while holding self.lock.

        Optional `record` is appended to round_history if provided.
        """
        if record is not None:
            self.round_history.append(record)
        # Finalize the current round
        chain_finalized = True
        if finalize and self.blockchain_client:
            chain_finalized = self.blockchain_client.finalize_round(
                self.current_round, hash_parameters(self.global_parameters)
            )
        if finalize and chain_finalized and self.persistence:
            self.persistence.finalize_round(self.current_round)
        elif finalize and not chain_finalized:
            if self.persistence and hasattr(self.persistence, "complete_round"):
                self.persistence.complete_round(self.current_round)
            # Keep the already aggregated update set and freeze the timer.  A
            # later monitor tick retries finalization; it never aggregates it again.
            self.round_start_time = None
            self._finalization_attempts += 1
            if self._finalization_attempts >= FINALIZE_MAX_RETRIES:
                self._finalization_pending = False
                self._terminal_error = "blockchain finalization retry budget exhausted"
                logger.critical(
                    "Round %d finalization is terminally blocked after"
                    " %d attempts; operator recovery required",
                    self.current_round,
                    self._finalization_attempts,
                )
                self._save_recovery_locked()
                return
            delay = FINALIZE_RETRY_BASE_SECONDS * (2 ** (self._finalization_attempts - 1))
            self._next_finalization_retry = time.time() + delay
            self._finalization_pending = True
            logger.error(
                "Round %d remains unfinalized; retry %d/%d in %.1fs",
                self.current_round,
                self._finalization_attempts,
                FINALIZE_MAX_RETRIES,
                delay,
            )
            self._save_recovery_locked()
            return

        self._finalization_pending = False
        self._finalization_attempts = 0
        self._next_finalization_retry = None
        self._terminal_error = None
        self.pending_updates.clear()

        self.current_round += 1
        if self.current_round > self.num_rounds:
            logger.info("All %d rounds completed.", self.num_rounds)
            self._round_active = False
            self._done_event.set()
        else:
            self.round_start_time = time.time()
            if self.require_signatures:
                self.update_verifier.set_round(
                    self.current_round,
                    accepted_model_versions={hash_parameters(self.global_parameters)}
                    if self.global_parameters
                    else {INITIAL_MODEL_VERSION},
                )
            if self.blockchain_client:
                bc_ok = self.blockchain_client.create_round(
                    self.current_round,
                    hash_parameters(self.global_parameters)
                    if self.global_parameters
                    else INITIAL_MODEL_VERSION,
                )
                if not bc_ok:
                    logger.error("Blockchain round %d creation failed", self.current_round)
                else:
                    if not self.blockchain_client.activate_round(self.current_round):
                        logger.error("Blockchain round %d activation failed", self.current_round)
            if self.persistence:
                self.persistence.start_round(
                    self.current_round,
                    hash_parameters(self.global_parameters)
                    if self.global_parameters
                    else INITIAL_MODEL_VERSION,
                )
            self._round_active = True
            logger.info("Round %d started.", self.current_round)

    # ------------------------------------------------------------------
    # Blocking wait
    # ------------------------------------------------------------------

    def wait_until_done(self, timeout: float | None = None) -> bool:
        return self._done_event.wait(timeout=timeout)


def _avg_metrics(metrics_list: list[dict[str, float]]) -> dict[str, float]:
    if not metrics_list:
        return {}
    keys: set[str] = set()
    for m in metrics_list:
        keys.update(m.keys())
    averaged: dict[str, float] = {}
    for k in sorted(keys):
        vals = [
            float(m[k])
            for m in metrics_list
            if k in m
            and m[k] is not None
            and isinstance(m[k], (int, float))
            and math.isfinite(m[k])
        ]
        if vals:
            averaged[k] = sum(vals) / len(vals)
    return averaged


# ---------------------------------------------------------------------------
# HTTP request handler
# ---------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    MAX_BODY_BYTES = int(os.getenv("COORDINATOR_MAX_BODY_BYTES", str(128 * 1024 * 1024)))
    """Minimal HTTP handler wired to CoordinatorState."""

    state: CoordinatorState  # injected by server factory
    _client_limiter: PerClientConcurrencyLimiter

    def log_message(self, fmt: str, *args: Any) -> None:  # suppress access log
        pass

    # ---- routing ----------------------------------------------------------

    def do_GET(self) -> None:
        if self.path == "/health":
            self._respond_json(200, {"status": "ok"})
            return
        if self.path == "/metrics":
            st = self.state.get_status()
            lines = [
                "# HELP trustfl_coordinator_round_number Current round number",
                "# TYPE trustfl_coordinator_round_number gauge",
                f"trustfl_coordinator_round_number {int(st.get('round_number') or 0)}",
                "# HELP trustfl_coordinator_lease_held Whether coordinator holds the active lease",
                "# TYPE trustfl_coordinator_lease_held gauge",
                f"trustfl_coordinator_lease_held {1 if not getattr(self.state, '_lease_fenced', False) else 0}",
                "# HELP trustfl_coordinator_accepted_updates Number of accepted updates in current round",
                "# TYPE trustfl_coordinator_accepted_updates gauge",
                f"trustfl_coordinator_accepted_updates {int(st.get('received_updates') or 0)}",
                "# HELP trustfl_coordinator_rate_limited_total Total rate-limited requests",
                "# TYPE trustfl_coordinator_rate_limited_total counter",
                f"trustfl_coordinator_rate_limited_total {int(getattr(self.state, '_rate_limited_total', 0))}",
                "# HELP trustfl_coordinator_audit_events_total Total coordinator security audit events",
                "# TYPE trustfl_coordinator_audit_events_total counter",
                f"trustfl_coordinator_audit_events_total {int(getattr(self.state, '_audit_events_total', 0))}",
                "# HELP trustfl_chain_permanent_failures_total Total permanent blockchain call failures (not retried)",
                "# TYPE trustfl_chain_permanent_failures_total counter",
            ]
            with getattr(self.state, "_chain_failures_lock", threading.Lock()):
                perm_counts = dict(getattr(self.state, "_chain_permanent_failures", {}))
            for fn_name, count in sorted(perm_counts.items()):
                lines.append(
                    f'trustfl_chain_permanent_failures_total{{function="{fn_name}"}} {int(count)}'
                )
            body = ("\n".join(lines) + "\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/status":
            import hmac

            admin_key = os.getenv("API_ADMIN_KEY", "")
            auth_hdr = self.headers.get("Authorization", "")
            supplied = auth_hdr.removeprefix("Bearer ").strip()
            if (
                admin_key
                and auth_hdr.startswith("Bearer ")
                and hmac.compare_digest(supplied.encode("utf-8"), admin_key.encode("utf-8"))
            ):
                self._respond_json(200, self.state.get_status())
                return
            if not self._protocol_supported():
                return
            cid = self.headers.get("X-TrustFL-Client-ID", "")
            if not self._request_authorized(cid, b""):
                self._respond_json(401, {"error": "authentication required"})
                return
            full_status = self.state.get_status()
            self._respond_json(
                200,
                {
                    "current_round": full_status.get("current_round"),
                    "status": full_status.get("status"),
                },
            )
            return
        if not self._protocol_supported():
            return
        cid = self.headers.get("X-TrustFL-Client-ID", "")
        if not self._request_authorized(cid, b""):
            self._respond_json(401, {"error": "authentication required"})
        elif self.path.startswith("/round/instructions/"):
            requested_cid = self.path.split("/")[-1]
            if requested_cid != cid:
                self._respond_json(403, {"error": "client identity mismatch"})
            else:
                self._respond_json(200, self.state.get_round_instructions(cid))
        else:
            self._respond_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        # Serialize heavy /submit JSON decoding/verification across threads so concurrent
        # multi-client submissions cannot spike coordinator RSS simultaneously.
        if self.path == "/submit":
            sem = getattr(self, "_submit_semaphore", None)
            if sem is not None:
                with sem:
                    self._handle_post_request()
                    gc.collect()
                return
        self._handle_post_request()

    def _handle_post_request(self) -> None:
        limiter_acquired = False
        try:
            raw, data = self._read_body()
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            return
        try:
            if not self._protocol_supported():
                return
            if self.path == "/register":
                if (
                    not self._insecure_dev_enabled()
                    and not self._registration_request_signature_valid(data, raw)
                ) or not self._registration_authorized(data):
                    self._respond_json(401, {"error": "invalid enrollment proof or credential"})
                    return
            elif not verify_client_id_binding(
                self.headers.get("X-TrustFL-Client-ID", ""), str(data.get("client_id", ""))
            ):
                self._respond_json(
                    403, {"error": "claimed client id does not match authenticated client"}
                )
                return
            elif not self._request_authorized(str(data.get("client_id", "")), raw):
                self._respond_json(401, {"error": "client authentication required"})
                return
            elif self.path == "/submit" and not self._client_limiter.acquire(
                str(data["client_id"])
            ):
                self._respond_json(429, {"error": "too many concurrent requests for client"})
                return
            elif self.path == "/submit":
                limiter_acquired = True
            try:
                self._do_post(data)
            except (KeyError, TypeError, ValueError) as exc:
                self._respond_json(400, {"error": f"invalid request: {exc}"})
        finally:
            if limiter_acquired:
                self._client_limiter.release(str(data["client_id"]))
            data.clear()
            del data
            del raw

    def _do_post(self, data: dict[str, Any]) -> None:
        if self.path == "/register":
            req = RegisterRequest.from_dict(data)
            ok = self.state.register_client(req.client_id, req.capabilities)
            resp = RegisterResponse(accepted=ok)
            self._respond_json(200, resp.__dict__)

        elif self.path == "/heartbeat":
            req = HeartbeatRequest.from_dict(data)
            rnd = self.state.heartbeat(req.client_id, req.status)
            if rnd is None:
                self._respond_json(404, {"error": "unknown client"})
            else:
                resp = HeartbeatResponse(ok=True, server_round=rnd)
                self._respond_json(200, resp.__dict__)

        elif self.path == "/submit":
            req = SubmitUpdateRequest.from_dict(data)
            ok = self.state.submit_update(
                req.client_id,
                req.round_id,
                req.parameters,
                req.num_examples,
                req.metrics,
                req.metadata,
                req.signature,
                req.proof,
                req.public_signals,
                defer_aggregation=True,
            )
            resp = SubmitUpdateResponse(accepted=ok)
            self._respond_json(200, resp.__dict__)

        else:
            self._respond_json(404, {"error": "not found"})

    # ---- helpers ----------------------------------------------------------

    def _read_body(self) -> tuple[bytes, dict[str, Any]]:
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            self._respond_json(413, {"error": "chunked request bodies are not supported"})
            raise ValueError("chunked request body rejected")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None or not raw_length.isdigit():
            self._respond_json(400, {"error": "valid Content-Length is required"})
            raise ValueError("invalid Content-Length")
        length = int(raw_length)
        if length > self.MAX_BODY_BYTES:
            self._respond_json(413, {"error": "request body too large"})
            raise ValueError("request body too large")
        deadline_seconds = float(os.getenv("COORDINATOR_READ_DEADLINE_SECONDS", "30.0"))
        read_deadline = time.monotonic() + deadline_seconds
        connection_timeout = self.connection.gettimeout()

        def _read_chunk(size: int) -> bytes:
            # Bound each blocking read by the time left in the TOTAL deadline, so a client
            # that sends a byte and stalls cannot hold this thread for the socket timeout.
            remaining = read_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Request body read exceeded total wall-clock deadline")
            self.connection.settimeout(remaining)
            try:
                return self.rfile.read1(size)
            except (TimeoutError, OSError) as exc:
                if isinstance(exc, TimeoutError) or "timed out" in str(exc):
                    raise TimeoutError("Request body read exceeded total wall-clock deadline") from None
                raise
            finally:
                self.connection.settimeout(connection_timeout)

        try:
            raw = (
                read_body_with_deadline(
                    _read_chunk,
                    length,
                    int(os.getenv("COORDINATOR_MAX_BODY_BYTES", str(128 * 1024 * 1024))),
                    total_timeout_seconds=deadline_seconds,
                )
                if length
                else b"{}"
            )
        except TimeoutError:
            self._respond_json(408, {"error": "request body read timed out"})
            raise ValueError("request body read timed out") from None
        except (ValueError, EOFError) as exc:
            self._respond_json(400, {"error": str(exc)})
            raise ValueError(str(exc)) from exc
        try:
            data = json.loads(raw)
        except Exception:
            del raw
            raise
        if not isinstance(data, dict):
            self._respond_json(400, {"error": "JSON body must be an object"})
            raise ValueError("JSON body must be an object")
        return raw, data

    def _insecure_dev_enabled(self) -> bool:
        return os.getenv("COORDINATOR_INSECURE_DEV_AUTH", "false").lower() == "true"

    def _registration_authorized(self, data: dict[str, Any]) -> bool:
        """Require a proof of possession and an operator-provisioned identity binding."""
        # Disposable integration/development environments can opt in to the
        # legacy shared-token enrollment flow.  This branch is intentionally
        # before proof validation because old clients do not carry a proof.
        if self._insecure_dev_enabled():
            return self._legacy_token_authorized(data)
        cid = str(data.get("client_id", ""))
        capabilities = data.get("capabilities") or {}
        pubkey = capabilities.get("pubkey") or capabilities.get("public_key")
        nonce = str(capabilities.get("registration_nonce", ""))
        signature = str(capabilities.get("registration_signature", ""))
        if not cid or not pubkey or not nonce or not signature:
            return False
        allowlist: dict[str, str] = {}
        allowlist_raw = os.getenv("COORDINATOR_ENROLLMENT_ALLOWLIST")
        if allowlist_raw:
            try:
                allowlist = json.loads(allowlist_raw)
            except json.JSONDecodeError:
                logger.error("COORDINATOR_ENROLLMENT_ALLOWLIST is not valid JSON")
                return False
        allowlist_path = os.getenv("COORDINATOR_ENROLLMENT_ALLOWLIST_FILE")
        if not allowlist and allowlist_path and os.path.isfile(allowlist_path):
            try:
                with open(allowlist_path, encoding="utf-8") as f:
                    allowlist = json.load(f)
            except Exception as exc:
                logger.error(
                    "Failed to read COORDINATOR_ENROLLMENT_ALLOWLIST_FILE '%s': %s",
                    allowlist_path,
                    exc,
                )
                return False
        if not isinstance(allowlist, dict):
            logger.error("Coordinator enrollment allowlist must be a JSON object")
            return False
        expected_key = allowlist.get(cid)
        if not isinstance(expected_key, str) or not expected_key:
            return False
        # The allowlist binds approved client IDs. The shared API database
        # authoritatively binds the currently active key, allowing controlled
        # key rotation without trusting a stale allowlist key value.
        if get_environment() == "production":
            return self.state.verify_registration_proof(cid, str(pubkey), nonce, signature)
        if not hmac.compare_digest(expected_key, str(pubkey)):
            return False
        return self.state.verify_registration_proof(cid, str(pubkey), nonce, signature)

    def _registration_request_signature_valid(self, data: dict[str, Any], body: bytes) -> bool:
        cid = str(data.get("client_id", ""))
        capabilities = data.get("capabilities") or {}
        public_key = str(capabilities.get("pubkey") or capabilities.get("public_key") or "")
        if not verify_client_id_binding(self.headers.get("X-TrustFL-Client-ID", ""), cid):
            return False
        payload = build_request_signature_payload(
            self.command,
            self.path,
            self.headers.get("X-TrustFL-Timestamp", ""),
            self.headers.get("X-TrustFL-Nonce", ""),
            body_sha256_hex(body),
        )
        return _verify_public_key_signature(
            public_key, payload, self.headers.get("X-TrustFL-Signature", "")
        )

    def _protocol_supported(self) -> bool:
        if self._insecure_dev_enabled():
            return True
        if self.headers.get("X-TrustFL-Protocol-Version") == REQUEST_AUTH_PROTOCOL_VERSION:
            return True
        self._respond_json(
            426,
            {"error": f"protocol version {REQUEST_AUTH_PROTOCOL_VERSION} required for signed requests"},
        )
        return False

    def _request_authorized(self, cid: str, body: bytes) -> bool:
        if self._insecure_dev_enabled():
            return self._legacy_token_authorized({})
        return self.state.verify_request_proof(
            cid,
            self.command,
            self.path,
            self.headers.get("X-TrustFL-Timestamp", ""),
            self.headers.get("X-TrustFL-Nonce", ""),
            self.headers.get("X-TrustFL-Signature", ""),
            body,
        )

    def _legacy_token_authorized(self, data: dict[str, Any]) -> bool:
        expected = os.getenv("COORDINATOR_ENROLLMENT_TOKEN", "")
        if not expected:
            return True
        supplied = self.headers.get("Authorization", "").removeprefix("Bearer ").strip() or str(
            data.get("credential", "")
        )
        return hmac.compare_digest(supplied, expected)

    def _respond_json(self, code: int, body: dict[str, Any]) -> None:
        payload = json.dumps(body, separators=(",", ":")).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            logger.warning(
                "Client closed connection before receiving %s %s response (%d)",
                self.command,
                self.path,
                code,
            )
        finally:
            del payload


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


class CoordinatorServer:
    """
    Wraps CoordinatorState + HTTPServer in one convenient object.

    Usage::

        server = CoordinatorServer(host="0.0.0.0", port=8100, min_clients=2)
        server.start()           # non-blocking, returns immediately
        server.state.wait_until_done(timeout=120)
        server.stop()
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8100,
        min_clients: int = 2,
        num_rounds: int = 3,
        round_timeout_seconds: float = 60.0,
        heartbeat_timeout_seconds: float = 30.0,
        monitor_interval_seconds: float = 0.5,
        blockchain_client=None,
        require_signatures: bool | None = None,
        storage_client=None,
        persistence=None,
        zkp_verifier: ZKPVerifier | None = None,
        require_zkp: bool | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.monitor_interval = monitor_interval_seconds
        self.blockchain_client = blockchain_client
        self.persistence = persistence
        if (
            os.getenv("TRUSTFL_SIGNER_BACKEND", "").lower() == "vault"
            or os.getenv("COORDINATOR_SIGNER_KEY_PATH")
        ):
            from packages.crypto.trustfl_crypto.key_signer import build_signer_from_env

            self.signer = build_signer_from_env(
                os.getenv("COORDINATOR_SIGNER_KEY_PATH", "/tmp/trustfl_coordinator.enc"),
                key_name=os.getenv("COORDINATOR_VAULT_KEY_NAME", "trustfl-coordinator"),
            )
        else:
            self.signer = None
        if is_production_like() and self.signer is None:
            raise RuntimeError(
                "Coordinator signer is required in production: "
                "set TRUSTFL_SIGNER_BACKEND=vault or COORDINATOR_SIGNER_KEY_PATH"
            )

        self.state = CoordinatorState(
            min_clients=min_clients,
            num_rounds=num_rounds,
            round_timeout_seconds=round_timeout_seconds,
            heartbeat_timeout_seconds=heartbeat_timeout_seconds,
            blockchain_client=self.blockchain_client,
            require_signatures=require_signatures,
            storage_client=storage_client,
            persistence=persistence,
            zkp_verifier=zkp_verifier,
            require_zkp=require_zkp,
        )
        self.state.signer = self.signer

        # Build the HTTP server with the state injected via closure
        state = self.state

        class BoundHandler(_Handler):
            pass

        BoundHandler.state = state
        BoundHandler._submit_semaphore = threading.Semaphore(
            max(1, int(os.getenv("COORDINATOR_MAX_CONCURRENT_SUBMITS", "1")))
        )
        BoundHandler._client_limiter = PerClientConcurrencyLimiter(
            max(1, int(os.getenv("COORDINATOR_MAX_CONCURRENT_REQUESTS_PER_CLIENT", "2")))
        )

        class TimeoutThreadingHTTPServer(ThreadingHTTPServer):
            daemon_threads = True

            def get_request(self):  # type: ignore[no-untyped-def]
                sock, address = super().get_request()
                sock.settimeout(float(os.getenv("COORDINATOR_CONNECTION_TIMEOUT_SECONDS", "120")))
                return sock, address

        self._httpd = TimeoutThreadingHTTPServer((host, port), BoundHandler)
        self._httpd.timeout = 0.5  # so serve_forever can be interrupted quickly

        tls_cert = os.getenv("COORDINATOR_TLS_CERT")
        tls_key = os.getenv("COORDINATOR_TLS_KEY")
        self.tls_enabled = bool(tls_cert and tls_key)
        if self.tls_enabled:
            import ssl

            ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ssl_ctx.load_cert_chain(certfile=tls_cert, keyfile=tls_key)
            self._httpd.socket = ssl_ctx.wrap_socket(self._httpd.socket, server_side=True)
            logger.info("TLS enabled on coordinator with cert=%s", tls_cert)

        self._http_thread: threading.Thread | None = None
        self._monitor_thread: threading.Thread | None = None
        self._lease_renewal_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    # ------------------------------------------------------------------

    def start(self) -> None:
        validate_production_safety()
        """Start HTTP + monitor threads (non-blocking)."""
        self._http_thread = threading.Thread(
            target=self._serve_http, daemon=True, name="coord-http"
        )
        self._http_thread.start()

        if self.persistence and hasattr(self.persistence, "acquire_lease"):
            self._lease_renewal_thread = threading.Thread(
                target=self._lease_renewal_loop, daemon=True, name="coord-lease-renewal"
            )
            self._lease_renewal_thread.start()

        self._monitor_thread = threading.Thread(
            target=self._monitor_loop, daemon=True, name="coord-monitor"
        )
        self._monitor_thread.start()
        logger.info("CoordinatorServer started on %s:%d", self.host, self.port)

    def stop(self) -> None:
        if getattr(self, "persistence", None) and hasattr(self.persistence, "release_lease"):
            self.persistence.release_lease()
        self._stop_event.set()
        self.state._monitor_wakeup.set()
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._http_thread:
            self._http_thread.join(timeout=3)
        if self._monitor_thread:
            self._monitor_thread.join(timeout=3)
        if self._lease_renewal_thread:
            self._lease_renewal_thread.join(timeout=3)
        logger.info("CoordinatorServer stopped.")

    # ------------------------------------------------------------------

    def _serve_http(self) -> None:
        try:
            self._httpd.serve_forever(poll_interval=0.5)
        except Exception:
            pass

    def _monitor_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.state.monitor_tick()
            except Exception as exc:
                logger.error("Monitor error: %s", exc)
            self.state._monitor_wakeup.wait(timeout=self.monitor_interval)
            self.state._monitor_wakeup.clear()

    def _lease_renewal_loop(self) -> None:
        """Renew independently of monitor work, well before lease expiry."""
        ttl_seconds = max(1, int(os.getenv("COORDINATOR_LEASE_TTL_SECONDS", "30")))
        renewal_interval = max(0.05, ttl_seconds / 3)
        while not self._stop_event.is_set():
            try:
                renewed = self.persistence.acquire_lease(ttl_seconds=ttl_seconds)
            except Exception:
                logger.exception("Coordinator lease renewal failed; fencing this instance")
                renewed = False
            if not renewed:
                logger.error("Coordinator lease lost; immediately fencing this instance")
                self.state.fence_lease_loss()
                return
            if self._stop_event.wait(renewal_interval):
                return
