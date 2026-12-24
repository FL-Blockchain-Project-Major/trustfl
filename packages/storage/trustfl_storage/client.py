import base64
import hashlib
import logging
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

import requests

from packages.storage.trustfl_storage.safe_store import (
    SafeLocalArtifactStore,
    decrypt_artifact_envelope,
    encrypt_artifact_envelope,
)

logger = logging.getLogger(__name__)


@dataclass
class ArtifactMetadata:
    uri: str
    sha256_hash: str
    size: int
    model_version: str
    round_id: int
    client_id: str | None = None  # None for global model
    update_id: str | None = None  # None for global model


class StorageClient(ABC):
    @abstractmethod
    def save_artifact(
        self,
        data: bytes,
        model_version: str,
        round_id: int,
        client_id: str | None = None,
        update_id: str | None = None,
    ) -> ArtifactMetadata:
        pass

    @abstractmethod
    def load_artifact(self, uri: str, expected_hash: str) -> bytes:
        pass


def compute_sha256(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


class LocalStorageClient(StorageClient):
    """Local filesystem backed by SafeLocalArtifactStore with optional AES-256-GCM encryption."""

    def __init__(self, base_dir: str, encryption_key: bytes | None = None):
        from packages.env_safety import is_production_like

        self.base_dir = base_dir
        self._store = SafeLocalArtifactStore(base_dir)
        if encryption_key is not None:
            self._dek: bytes | None = encryption_key
        else:
            raw_b64 = os.getenv("TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64", "").strip()
            self._dek = base64.b64decode(raw_b64) if raw_b64 else None
        if self._dek is None and is_production_like():
            raise RuntimeError(
                "LocalStorageClient requires TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64 in production"
            )
        if self._dek is not None and len(self._dek) != 32:
            raise ValueError("TRUSTFL_ARTIFACT_ENCRYPTION_KEY_B64 must decode to 32 bytes")

    def save_artifact(
        self,
        data: bytes,
        model_version: str,
        round_id: int,
        client_id: str | None = None,
        update_id: str | None = None,
    ) -> ArtifactMetadata:
        sha256_hash = compute_sha256(data)
        size = len(data)
        filename = f"{sha256_hash.removeprefix('sha256:')}.bin"
        payload = encrypt_artifact_envelope(data, self._dek) if self._dek is not None else data
        filepath = self._store.write_atomic(filename, payload)

        return ArtifactMetadata(
            uri=f"file://{filepath}",
            sha256_hash=sha256_hash,
            size=size,
            model_version=model_version,
            round_id=round_id,
            client_id=client_id,
            update_id=update_id,
        )

    def load_artifact(self, uri: str, expected_hash: str) -> bytes:
        if not uri.startswith("file://"):
            raise ValueError("Invalid URI for LocalStorageClient")

        filepath = uri[len("file://") :]
        rel_path = os.path.relpath(filepath, self._store.root)
        raw = self._store.load_artifact(rel_path)
        data = decrypt_artifact_envelope(raw, self._dek) if self._dek is not None else raw

        actual_hash = compute_sha256(data)
        if actual_hash != expected_hash:
            raise ValueError(f"Hash mismatch! Expected {expected_hash}, got {actual_hash}")

        return data


class IPFSStorageClient(StorageClient):
    """IPFS-compatible storage for model artifacts with pinning & replica failover."""

    def __init__(
        self,
        api_url: str = "http://127.0.0.1:5001",
        replica_urls: list[str] | None = None,
        pin: bool = True,
    ):
        self.api_url = api_url.rstrip("/")
        if replica_urls is None:
            raw_replicas = os.getenv("IPFS_REPLICA_URLS", "")
            self.replica_urls = [
                u.strip().rstrip("/") for u in raw_replicas.split(",") if u.strip()
            ]
        else:
            self.replica_urls = [u.strip().rstrip("/") for u in replica_urls if u.strip()]
        self.pin = pin
        configured_minimum = os.getenv("IPFS_MIN_REPLICAS")
        self.min_replicas = int(configured_minimum) if configured_minimum else 1
        if self.min_replicas < 1:
            raise ValueError("IPFS_MIN_REPLICAS must be at least 1")
        self.timeout = (
            float(os.getenv("IPFS_CONNECT_TIMEOUT_SECONDS", "5")),
            float(os.getenv("IPFS_READ_TIMEOUT_SECONDS", "120")),
        )
        self.max_retries = max(1, int(os.getenv("IPFS_MAX_RETRIES", "3")))
        self.retry_backoff_seconds = max(0.0, float(os.getenv("IPFS_RETRY_BACKOFF_SECONDS", "1.0")))

    def _endpoints(self) -> list[str]:
        seen: list[str] = []
        for url in [self.api_url, *self.replica_urls]:
            if url and url not in seen:
                seen.append(url)
        return seen

    def _post_with_retry(self, url: str, **kwargs):
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = requests.post(url, timeout=self.timeout, **kwargs)
                resp.raise_for_status()
                return resp
            except requests.HTTPError as exc:
                last_exc = exc
                status = exc.response.status_code if exc.response is not None else None
                # Do not retry client 4xx errors other than 408/429
                if status is not None and 400 <= status < 500 and status not in (408, 429):
                    raise
            except requests.RequestException as exc:
                last_exc = exc
            if attempt < self.max_retries - 1 and self.retry_backoff_seconds > 0:
                time.sleep(self.retry_backoff_seconds * (2**attempt))
        assert last_exc is not None
        raise last_exc

    def save_artifact(
        self,
        data: bytes,
        model_version: str,
        round_id: int,
        client_id: str | None = None,
        update_id: str | None = None,
    ) -> ArtifactMetadata:
        sha256_hash = compute_sha256(data)
        size = len(data)
        pin_param = "true" if self.pin else "false"

        cid: str | None = None
        last_exc: Exception | None = None
        primary_used: str | None = None
        for endpoint in self._endpoints():
            try:
                files = {"file": ("artifact.bin", data, "application/octet-stream")}
                resp = self._post_with_retry(
                    f"{endpoint}/api/v0/add",
                    params={"pin": pin_param},
                    files=files,
                )
                cid = resp.json()["Hash"]
                primary_used = endpoint
                break
            except Exception as exc:
                logger.warning("IPFS upload failed on %s: %s", endpoint, exc)
                last_exc = exc

        if cid is None:
            assert last_exc is not None
            raise last_exc

        # Replicate and pin onto remaining healthy replicas.  A successful HTTP
        # response is insufficient: every node must return the same CID and the
        # configured durability policy must be met before the artifact is exposed.
        replicated = 1
        failures: list[str] = []
        for replica in self._endpoints():
            if replica == primary_used:
                continue
            try:
                files = {"file": ("artifact.bin", data, "application/octet-stream")}
                rep_resp = self._post_with_retry(
                    f"{replica}/api/v0/add",
                    params={"pin": "true"},
                    files=files,
                )
                replica_cid = rep_resp.json().get("Hash")
                if replica_cid != cid:
                    raise ValueError(
                        f"replica {replica} returned CID {replica_cid!r}, expected {cid!r}"
                    )
                replicated += 1
            except Exception as exc:
                logger.warning("IPFS replica pin failed on %s for %s: %s", replica, cid, exc)
                failures.append(f"{replica}: {exc}")

        if replicated < self.min_replicas:
            raise OSError(
                f"IPFS replication policy not met for {cid}: {replicated}/{self.min_replicas} "
                f"successful replicas; failures: {'; '.join(failures) or 'none'}"
            )

        return ArtifactMetadata(
            uri=f"ipfs://{cid}",
            sha256_hash=sha256_hash,
            size=size,
            model_version=model_version,
            round_id=round_id,
            client_id=client_id,
            update_id=update_id,
        )

    def load_artifact(self, uri: str, expected_hash: str) -> bytes:
        if not uri.startswith("ipfs://"):
            raise ValueError("Invalid URI for IPFSStorageClient")

        cid = uri[len("ipfs://") :]
        last_exc: Exception | None = None
        for endpoint in self._endpoints():
            try:
                resp = self._post_with_retry(
                    f"{endpoint}/api/v0/cat",
                    params={"arg": cid},
                )
                data = resp.content
                actual_hash = compute_sha256(data)
                if actual_hash != expected_hash:
                    raise ValueError(f"Hash mismatch! Expected {expected_hash}, got {actual_hash}")
                return data
            except ValueError:
                raise
            except Exception as exc:
                logger.warning("IPFS fetch failed on %s for %s: %s", endpoint, cid, exc)
                last_exc = exc

        assert last_exc is not None
        raise last_exc
