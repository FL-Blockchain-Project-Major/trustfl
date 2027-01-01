"""
Distributed client agent for TrustFL.

Connects to a remote coordinator over HTTP, polls for round instructions,
trains locally, and submits updates.  No shared filesystem is required.

Lifecycle per step():
  1. Heartbeat  →  server updates client TTL
  2. GET /round/instructions/<cid>  →  check if round is active
  3. If active: train locally → POST /submit
  4. Sleep poll_interval

Retry logic wraps every HTTP call (max_retries with exponential back-off).
"""

from __future__ import annotations

import base64
import contextlib
import gc
import http.client
import ipaddress
import json
import logging
import os
import random
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from trustfl_crypto.request_auth import body_sha256_hex, build_request_signature_payload

from packages.crypto.trustfl_crypto.canonical import streaming_canonical_sha256_digest
from packages.crypto.trustfl_crypto.key_signer import build_signer_from_env
from packages.crypto.trustfl_crypto.keys import (
    ClientIdentity,
    EnvironmentIdentityKeyStore,
    FileIdentityKeyStore,
)
from packages.crypto.trustfl_crypto.signer import UpdateSigner
from packages.env_safety import get_environment

logger = logging.getLogger(__name__)


def backoff_delay(
    attempt: int,
    base: float,
    cap: float = 30.0,
    rng: random.Random | None = None,
) -> float:
    """Capped exponential backoff with full jitter in [0, min(cap, base * 2**attempt)]."""
    upper = min(float(cap), float(base) * (2**attempt))
    source = rng if rng is not None else random
    return float(source.uniform(0.0, max(0.0, upper)))

# After this many consecutive failed status polls, a client that has already
# submitted at least one round will treat the coordinator as "done" and exit.
_UNREACHABLE_EXIT_THRESHOLD = 5

# Type alias for the local training function
TrainFn = Callable[
    [int, list[list[float]], dict[str, Any]],  # round_id, params, config
    tuple,  # (new_params, num_examples, metrics)
]


def _is_loopback_host(host: str) -> bool:
    if host.lower() in ("localhost", "127.0.0.1", "::1") or host.lower().endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_coordinator_endpoint(
    coordinator_url: str,
    *,
    environment: str,
    ca_bundle: str | None,
) -> None:
    parsed = urllib.parse.urlparse(coordinator_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Coordinator URL must be an absolute HTTP(S) URL")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Coordinator URL must not contain credentials or a fragment")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Coordinator URL has an invalid port") from exc

    if environment.lower() == "production" and parsed.scheme != "https":
        if parsed.scheme != "http" or not _is_loopback_host(parsed.hostname):
            raise ValueError(
                f"Plain HTTP to '{coordinator_url}' is refused in production. "
                "Configure HTTPS or use a loopback address behind a secure tunnel."
            )
    if ca_bundle and not Path(ca_bundle).is_file():
        raise FileNotFoundError(f"Coordinator CA bundle is missing: {ca_bundle}")


class DistributedClientAgent:
    """
    HTTP-based client that polls the coordinator and submits FL updates.

    Parameters
    ----------
    client_id : str
    coordinator_url : str
        e.g. "http://127.0.0.1:8100"
    train_fn : TrainFn
        Callable(round_id, global_params, config) → (new_params, n_examples, metrics)
    poll_interval : float
        Seconds between each step() call.
    max_retries : int
    retry_delay : float
    training_timeout_seconds : float
        If training takes longer, the update is dropped.
    ca_bundle : str | None
        Path to custom CA bundle for verifying coordinator TLS certificates.
    """

    def __init__(
        self,
        client_id: str,
        coordinator_url: str,
        train_fn: TrainFn,
        poll_interval: float = 2.0,
        max_retries: int = 3,
        retry_delay: float = 1.0,
        training_timeout_seconds: float = 300.0,
        connection_timeout_seconds: float = 60.0,
        federation_id: str = "fed-default",
        identity: ClientIdentity | None = None,
        identity_path: str | None = None,
        ca_bundle: str | None = None,
        outage_tolerance_seconds: float | None = None,
    ) -> None:
        self.client_id = client_id
        self.coordinator_url = coordinator_url.rstrip("/")
        self.ca_bundle = (
            ca_bundle or os.getenv("FL_CA_BUNDLE") or os.getenv("COORDINATOR_CA_BUNDLE")
        )
        validate_coordinator_endpoint(
            self.coordinator_url,
            environment=get_environment(),
            ca_bundle=self.ca_bundle,
        )
        self.train_fn = train_fn
        self.poll_interval = poll_interval
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.training_timeout = training_timeout_seconds
        self.connection_timeout = connection_timeout_seconds
        self.outage_tolerance_seconds = max(
            0.0,
            float(
                outage_tolerance_seconds
                if outage_tolerance_seconds is not None
                else os.getenv("FL_COORDINATOR_OUTAGE_TOLERANCE_SECONDS", "600")
            ),
        )
        self.federation_id = federation_id
        # Identity is durable by default.  Deployments should override this with
        # FL_IDENTITY_PATH (the Compose services mount a per-client key volume).
        # Keeping the client ID in the path prevents accidental key sharing.
        raw_state_dir = Path(os.getenv("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
        try:
            raw_state_dir.mkdir(parents=True, exist_ok=True)
            state_base = raw_state_dir
        except OSError:
            state_base = Path("/tmp/trustfl_state")
            state_base.mkdir(parents=True, exist_ok=True)

        default_identity_path = state_base / "trustfl" / "keys" / client_id / "private.pem"
        target_identity_path = Path(identity_path) if identity_path else default_identity_path
        if identity is not None:
            self.identity = identity
        else:
            if get_environment() == "production":
                key_store = os.getenv("FL_KEY_STORE", "").lower()
                if key_store == "environment":
                    self.identity = EnvironmentIdentityKeyStore().load(client_id)
                elif key_store == "file":
                    if not identity_path:
                        raise RuntimeError(
                            "Production clients using FL_KEY_STORE=file require FL_IDENTITY_PATH"
                        )
                    self.identity = FileIdentityKeyStore(Path(identity_path)).load(client_id)
                else:
                    raise RuntimeError(
                        "Production clients require FL_KEY_STORE=file or environment"
                    )
            else:
                try:
                    self.identity = ClientIdentity.load_or_generate(client_id, target_identity_path)
                except OSError:
                    logger.warning(
                        "[%s] Key path %s is not writable; falling back to ephemeral in-memory identity",
                        client_id,
                        target_identity_path,
                    )
                    self.identity = ClientIdentity.generate(client_id)
        self.signer = UpdateSigner(self.identity, federation_id)
        self.request_signer = build_signer_from_env(
            f"{target_identity_path}.enc",
            key_name=f"trustfl-{client_id}",
        )
        self.enrollment_token = os.getenv("COORDINATOR_ENROLLMENT_TOKEN", "")

        self._stop_event = threading.Event()
        self._bg_thread: threading.Thread | None = None
        self._registered = False
        self.failed = False

        self.last_round_submitted: int = 0
        self.status = "IDLE"
        self._cached_round_submission: dict[str, Any] | None = None
        # Number of consecutive status-poll failures that trigger an exit once
        # at least one round has been submitted.  When the coordinator shuts
        # down immediately after finishing, clients never see a DONE/ABORTED
        # response, so we infer "federation complete" from persistent
        # unreachability.
        self._consecutive_failures: int = 0
        self._outage_started_at: float | None = None
        self._outage_attempt: int = 0
        self._last_http_status: int | None = None
        self._fatal_error: bool = False
        self._needs_reregister: bool = False
        self.coordinator_unreachable: bool = False
        self.federation_complete: bool = False

    @property
    def is_registered(self) -> bool:
        return self._registered

    @staticmethod
    def _is_loopback(host: str) -> bool:
        return _is_loopback_host(host)

    def _enter_outage(self, reason: str) -> None:
        if self._outage_started_at is None:
            self._outage_started_at = time.monotonic()
            self._outage_attempt = 0
            if self._registered:
                self._needs_reregister = True
            logger.warning(
                "[%s] Coordinator outage detected (%s); retrying for up to %.1fs.",
                self.client_id,
                reason,
                self.outage_tolerance_seconds,
            )

    def _clear_outage(self) -> None:
        if self._outage_started_at is not None:
            elapsed = time.monotonic() - self._outage_started_at
            logger.info(
                "[%s] Coordinator recovered after %.1fs outage.",
                self.client_id,
                elapsed,
            )
            self._outage_started_at = None
            self._outage_attempt = 0

    def _handle_outage_wait(self, reason: str) -> bool:
        """Wait with capped exponential backoff + jitter during an outage.

        Returns True when the outage tolerance budget is exhausted and the agent must stop.
        """
        self._enter_outage(reason)
        assert self._outage_started_at is not None
        elapsed = time.monotonic() - self._outage_started_at
        if elapsed >= self.outage_tolerance_seconds:
            logger.error(
                "[%s] Coordinator outage exceeded tolerance (%.1fs >= %.1fs); exiting.",
                self.client_id,
                elapsed,
                self.outage_tolerance_seconds,
            )
            self.failed = True
            self.coordinator_unreachable = True
            self.federation_complete = False
            self._stop_event.set()
            return True
        delay = backoff_delay(self._outage_attempt, self.retry_delay, cap=30.0)
        remaining = max(0.0, self.outage_tolerance_seconds - elapsed)
        self._outage_attempt += 1
        self._stop_event.wait(timeout=min(delay, remaining))
        return False

    def register(self) -> bool:
        """POST /register; returns True on success."""
        nonce = uuid.uuid4().hex
        proof = b"|".join(
            (
                b"trustfl-registration-v1",
                self.client_id.encode(),
                self.identity.public_key_b64.encode(),
                nonce.encode(),
            )
        )
        payload = {
            "client_id": self.client_id,
            "capabilities": {
                "public_key": self.identity.public_key_b64,
                "registration_nonce": nonce,
                "registration_signature": base64.b64encode(self.identity.sign(proof)).decode(),
            },
        }
        resp = self._post("/register", payload)
        if resp and resp.get("accepted"):
            self._registered = True
            self._needs_reregister = False
            self._clear_outage()
            logger.info("[%s] Registered with coordinator.", self.client_id)
            return True
        if resp is not None and not resp.get("accepted"):
            # Coordinator explicitly rejected registration (enrollment/key mismatch).
            self._fatal_error = True
        logger.error("[%s] Registration failed: %s", self.client_id, resp)
        return False

    def step(self) -> bool:
        """
        One poll/train cycle.  Returns True if a training update was submitted.
        """
        if self._fatal_error:
            self.failed = True
            self._stop_event.set()
            return False

        # If we already detected an outage, probe /status before heartbeating to
        # avoid multiplying retry delays per poll cycle.
        if self._outage_started_at is None and not self._needs_reregister:
            self._heartbeat()
            if self._fatal_error:
                self.failed = True
                self._stop_event.set()
                return False

        # 2. Check if the federation is finished so the client can exit cleanly
        status = self._get_status()
        if self._fatal_error:
            self.failed = True
            self._stop_event.set()
            return False
        if status is None:
            if self.outage_tolerance_seconds > 0:
                reason = (
                    f"HTTP {self._last_http_status}"
                    if self._last_http_status is not None
                    else "unreachable"
                )
                self._handle_outage_wait(reason)
                return False
            # Legacy behavior when outage tolerance is explicitly disabled (0):
            if self.last_round_submitted > 0:
                self._consecutive_failures += 1
                logger.debug(
                    "[%s] Coordinator unreachable (failure %d/%d).",
                    self.client_id,
                    self._consecutive_failures,
                    _UNREACHABLE_EXIT_THRESHOLD,
                )
                if self._consecutive_failures >= _UNREACHABLE_EXIT_THRESHOLD:
                    logger.error(
                        "[%s] Coordinator unreachable for %d consecutive polls "
                        "after submitting round %d — exiting with unreachable state.",
                        self.client_id,
                        self._consecutive_failures,
                        self.last_round_submitted,
                    )
                    self.coordinator_unreachable = True
                    self.federation_complete = False
                    self._stop_event.set()
            return False

        # Coordinator responded — clear outage state and re-register if needed.
        self._consecutive_failures = 0
        if self._needs_reregister:
            if not self.register():
                if self._fatal_error:
                    self.failed = True
                    self._stop_event.set()
                elif self.outage_tolerance_seconds > 0:
                    self._handle_outage_wait("re-registration failed")
                return False
        else:
            self._clear_outage()

        if status.get("status") in ("DONE", "ABORTED"):
            logger.info(
                "[%s] Federation %s — stopping agent.",
                self.client_id,
                status.get("status"),
            )
            self.federation_complete = status.get("status") == "DONE"
            self.coordinator_unreachable = False
            self._stop_event.set()
            return False

        # 3. Fetch instructions
        instructions = self._get_round_instructions()
        if self._fatal_error:
            self.failed = True
            self._stop_event.set()
            return False
        if instructions is None:
            if self._needs_reregister:
                return False
            if self.outage_tolerance_seconds > 0 and (
                self._last_http_status is None or self._last_http_status >= 500
            ):
                self._handle_outage_wait("round instructions unavailable")
            return False

        if not instructions.get("is_active", False):
            return False

        round_id = instructions["round_id"]
        if round_id <= self.last_round_submitted:
            # Already trained for this round
            return False

        global_params = instructions.get("global_parameters", [])
        config = dict(instructions.get("config", {}))
        model_version = str(config.get("model_version", "initial"))
        # Drop our reference to instructions without mutating the returned dict.
        del instructions

        cached = self._cached_round_submission
        if (
            cached is not None
            and cached.get("model_version") == model_version
            and cached.get("round_id") == round_id
        ):
            new_params = cached["params"]
            n_examples = cached["n_examples"]
            metrics = cached["metrics"]
            del global_params
        else:
            # 3. Train with timeout.  Training heartbeats carry this state so the
            # coordinator can distinguish healthy CPU-bound work from a silent
            # client when deciding whether a round deadline has actually expired.
            self.status = "TRAINING"
            result = self._train_with_timeout(round_id, global_params, config)
            del global_params
            gc.collect()
            if result is None:
                self.status = "FAILED"
                return False
            new_params, n_examples, metrics = result
            self._cached_round_submission = {
                "round_id": round_id,
                "model_version": model_version,
                "params": new_params,
                "n_examples": n_examples,
                "metrics": metrics,
                "payload": None,
                "signed_at": 0.0,
            }

        # 4. Submit update (keep heartbeats alive while generating ZKP, signing, and posting)
        self.status = "TRAINING"
        with self._keep_alive_heartbeat():
            submitted = self._submit_update(
                round_id,
                new_params,
                n_examples,
                metrics,
                model_version,
            )
        if self._fatal_error:
            self.failed = True
            self._stop_event.set()
        elif submitted:
            self._cached_round_submission = None
            self.last_round_submitted = round_id
        elif self.outage_tolerance_seconds > 0 and (
            self._last_http_status is None or self._last_http_status >= 500
        ):
            self._handle_outage_wait("submit failed")
        del new_params
        gc.collect()
        self.status = "IDLE"
        return submitted

    def start_background_loop(self, wait_for_registration: bool = True) -> None:
        """
        Register then start a background thread that calls step() in a loop.
        """
        if wait_for_registration:
            default_deadline = (
                self.outage_tolerance_seconds if self.outage_tolerance_seconds > 0 else 300.0
            )
            deadline_s = float(os.getenv("FL_REGISTRATION_DEADLINE_SECONDS", str(default_deadline)))
            deadline_at = time.monotonic() + max(0.0, deadline_s)
            attempt = 0
            while True:
                if self.register():
                    break
                if self._fatal_error:
                    self.failed = True
                    logger.error(
                        "[%s] Registration rejected with fatal error (HTTP %s); exiting immediately.",
                        self.client_id,
                        self._last_http_status,
                    )
                    self._stop_event.set()
                    return
                if self.outage_tolerance_seconds <= 0 and attempt + 1 >= self.max_retries:
                    self.failed = True
                    logger.error(
                        "[%s] Could not register after %d attempts; exiting.",
                        self.client_id,
                        self.max_retries,
                    )
                    self._stop_event.set()
                    return
                if time.monotonic() >= deadline_at:
                    self.failed = True
                    logger.error(
                        "[%s] Registration deadline of %.1fs exceeded; exiting.",
                        self.client_id,
                        deadline_s,
                    )
                    self._stop_event.set()
                    return
                if self.outage_tolerance_seconds > 0:
                    self._enter_outage("registration unreachable")
                delay = backoff_delay(attempt, self.retry_delay, cap=30.0)
                attempt += 1
                remaining = max(0.0, deadline_at - time.monotonic())
                time.sleep(min(delay, remaining))

        self._bg_thread = threading.Thread(
            target=self._loop, daemon=True, name=f"agent-{self.client_id}"
        )
        self._bg_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._bg_thread:
            self._bg_thread.join(timeout=5)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.step()
            except Exception as exc:
                logger.error("[%s] Unhandled error in step: %s", self.client_id, exc)
            self._stop_event.wait(timeout=self.poll_interval)

    def _heartbeat(self) -> None:
        self._post("/heartbeat", {"client_id": self.client_id, "status": self.status})

    def _get_round_instructions(self) -> dict[str, Any] | None:
        return self._get(f"/round/instructions/{self.client_id}")

    def _get_status(self) -> dict[str, Any] | None:
        return self._get("/status")

    def _submit_update(
        self,
        round_id: int,
        params: list[list[float]],
        n_examples: int,
        metrics: dict[str, float],
        model_version: str,
    ) -> bool:
        cached = self._cached_round_submission
        payload = None
        if (
            cached is not None
            and cached.get("round_id") == round_id
            and cached.get("model_version") == model_version
            and cached.get("payload") is not None
            and time.time() - float(cached.get("signed_at", 0.0)) < 30.0
        ):
            payload = cached["payload"]
        else:
            from trustfl_zkp import field_from_text, generate_groth16_proof

            private_commitment = (
                int.from_bytes(
                    streaming_canonical_sha256_digest(
                        {"parameters": params, "num_examples": n_examples, "metrics": metrics},
                        sort_keys=True,
                    ),
                    "big",
                )
                % 21888242871839275222246405745257275088548364400416034343698204186575808495617
            )
            proof_result = generate_groth16_proof(
                int(field_from_text(self.client_id)),
                int(field_from_text(self.federation_id)),
                round_id,
                int(field_from_text(model_version)),
                private_commitment,
            )
            signed_update = self.signer.sign(
                round_id=round_id,
                model_version=model_version,
                parameters=params,
                num_examples=n_examples,
                metrics=metrics,
                public_commitment=proof_result["publicCommitment"],
            )
            payload = {
                "client_id": self.client_id,
                "round_id": round_id,
                "parameters": params,
                "num_examples": n_examples,
                "metrics": metrics,
                "metadata": signed_update.metadata.to_dict(),
                "signature": signed_update.signature_b64,
                "proof": proof_result["proof"],
                "public_signals": proof_result["publicSignals"],
            }
            if cached is not None and cached.get("round_id") == round_id:
                cached["payload"] = payload
                cached["signed_at"] = time.time()
        resp = self._post("/submit", payload)
        return bool(resp and resp.get("accepted"))

    @contextlib.contextmanager
    def _keep_alive_heartbeat(self) -> Iterator[None]:
        """Keep coordinator heartbeats flowing during blocking CPU or upload work."""
        heartbeat_stop = threading.Event()
        heartbeat_interval = min(max(self.poll_interval, 0.1), 5.0)

        def _keep_alive() -> None:
            while not heartbeat_stop.wait(heartbeat_interval):
                if self._stop_event.is_set():
                    return
                try:
                    self._heartbeat()
                except Exception as exc:  # pragma: no cover - HTTP helper handles failures
                    logger.warning("[%s] Training heartbeat failed: %s", self.client_id, exc)

        heartbeat_thread = threading.Thread(
            target=_keep_alive,
            daemon=True,
            name=f"training-heartbeat-{self.client_id}",
        )
        heartbeat_thread.start()
        try:
            yield
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=heartbeat_interval + 1.0)

    def _train_with_timeout(
        self,
        round_id: int,
        global_params: list[list[float]],
        config: dict[str, Any],
    ) -> tuple | None:
        """Run train_fn while preserving liveness heartbeats.

        Training real YOLO models can legitimately exceed a coordinator's
        heartbeat interval.  The polling thread cannot send heartbeats while it
        waits for training, so use a small companion thread to retain the
        client's active lease without changing coordinator timeout semantics.
        """
        result_holder: list[Any] = [None]
        exc_holder: list[Exception | None] = [None]

        def _run() -> None:
            try:
                res = self.train_fn(round_id, global_params, config)
                if os.getenv("TRUSTFL_DP_ENABLED", "false").strip().lower() == "true":
                    from packages.crypto.trustfl_crypto.dp import (
                        DPConfig,
                        GaussianAccountant,
                        apply_client_dp,
                    )

                    params, num_ex, metrics = res
                    dp_cfg = DPConfig(
                        enabled=True,
                        clip_norm=float(os.getenv("TRUSTFL_DP_CLIP_NORM", "1.0")),
                        noise_multiplier=float(os.getenv("TRUSTFL_DP_NOISE_MULTIPLIER", "1.1")),
                        epsilon_budget=float(os.getenv("TRUSTFL_DP_EPSILON_BUDGET", "10.0")),
                    )
                    dp_state_path = os.getenv(
                        "TRUSTFL_DP_STATE_PATH", f"/tmp/trustfl_dp_{self.client_id}.json"
                    )
                    accountant = GaussianAccountant.load(
                        dp_state_path, epsilon_budget=dp_cfg.epsilon_budget, delta=dp_cfg.delta
                    )
                    params = apply_client_dp(params, global_params or None, dp_cfg, accountant=accountant)
                    accountant.save(dp_state_path)
                    if isinstance(metrics, dict):
                        metrics["dp_epsilon_spent"] = round(accountant.epsilon_spent, 4)
                        metrics["dp_epsilon_budget"] = dp_cfg.epsilon_budget
                    res = (params, num_ex, metrics)
                result_holder[0] = res
            except Exception as exc:
                exc_holder[0] = exc

        t = threading.Thread(target=_run, daemon=True)
        with self._keep_alive_heartbeat():
            t.start()
            t.join(timeout=self.training_timeout)
        if t.is_alive():
            logger.warning(
                "[%s] Training timed out after %.1f s", self.client_id, self.training_timeout
            )
            return None
        if exc_holder[0]:
            logger.error("[%s] Training exception: %s", self.client_id, exc_holder[0])
            return None
        return result_holder[0]

    # ------------------------------------------------------------------
    # HTTP helpers with retry
    # ------------------------------------------------------------------

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        return self._request("POST", path, payload)

    def _get(self, path: str) -> dict[str, Any] | None:
        return self._request("GET", path, None)

    def _sign_request(self, proof: bytes) -> str:
        if os.getenv("TRUSTFL_SIGNER_BACKEND", "file").lower() == "vault":
            return self.request_signer.sign(proof)
        return base64.b64encode(self.identity.sign(proof)).decode()

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        url = self.coordinator_url + path
        data = json.dumps(payload, separators=(",", ":")).encode() if payload is not None else None
        ssl_context = None
        if url.startswith("https://"):
            if self.ca_bundle:
                ssl_context = ssl.create_default_context(cafile=self.ca_bundle)
            else:
                ssl_context = ssl.create_default_context()

        request_timeout = self.connection_timeout
        if request_timeout >= 10.0 and (
            path == "/submit" or path.startswith("/round/instructions/")
        ):
            request_timeout = max(request_timeout, 120.0)

        for attempt in range(self.max_retries):
            # Generate a fresh request timestamp/nonce per attempt so retries never
            # trigger coordinator request-replay rejection (401).
            timestamp = str(int(time.time()))
            nonce = uuid.uuid4().hex
            body = data or b""
            proof = build_request_signature_payload(
                method, path, timestamp, nonce, body_sha256_hex(body)
            )
            headers = {
                "Content-Type": "application/json",
                "X-TrustFL-Client-ID": self.client_id,
                "X-TrustFL-Timestamp": timestamp,
                "X-TrustFL-Nonce": nonce,
                "X-TrustFL-Signature": self._sign_request(proof),
                "X-TrustFL-Protocol-Version": "2",
            }
            token = self.enrollment_token
            if token:
                headers["Authorization"] = f"Bearer {token}"

            try:
                req = urllib.request.Request(url, data=data, headers=headers, method=method)
                with urllib.request.urlopen(
                    req, timeout=request_timeout, context=ssl_context
                ) as resp:
                    self._last_http_status = getattr(resp, "status", 200)
                    return json.loads(resp.read())
            except urllib.error.HTTPError as exc:
                self._last_http_status = exc.code
                logger.debug(
                    "[%s] %s %s attempt %d HTTP %d: %s",
                    self.client_id,
                    method,
                    path,
                    attempt + 1,
                    exc.code,
                    exc,
                )
                if exc.code == 404 and path != "/register" and self.outage_tolerance_seconds > 0:
                    # Coordinator may have restarted without this client session yet.
                    self._needs_reregister = True
                    break
                if 400 <= exc.code < 500 and exc.code not in (408, 429):
                    self._fatal_error = True
                    logger.error(
                        "[%s] Fatal HTTP %d from %s %s; not retrying.",
                        self.client_id,
                        exc.code,
                        method,
                        path,
                    )
                    break
                if attempt < self.max_retries - 1:
                    time.sleep(backoff_delay(attempt, self.retry_delay, cap=30.0))
            except (
                urllib.error.URLError,
                TimeoutError,
                http.client.HTTPException,
                ConnectionError,
                OSError,
            ) as exc:
                self._last_http_status = None
                logger.debug(
                    "[%s] %s %s attempt %d failed: %s",
                    self.client_id,
                    method,
                    path,
                    attempt + 1,
                    exc,
                )
                if attempt < self.max_retries - 1:
                    time.sleep(backoff_delay(attempt, self.retry_delay, cap=30.0))
            except Exception as exc:
                logger.debug("[%s] Request error: %s", self.client_id, exc)
                break
        return None
