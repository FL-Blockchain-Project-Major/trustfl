from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from apps.api.api.db.models import RoundStatus


class RoundCreate(BaseModel):
    federation_id: str
    round_number: int = Field(..., ge=1)
    model_version: str | None = None


class RoundStatusUpdate(BaseModel):
    status: RoundStatus
    global_model_artifact_id: str | None = None


class RoundOut(BaseModel):
    id: str
    federation_id: str
    round_number: int
    status: RoundStatus
    model_version: str | None
    global_model_artifact_id: str | None
    merkle_root: str | None = None
    merkle_leaves: list[str] | None = None
    coordinator_signature: str | None = None
    coordinator_public_key: str | None = None
    started_at: datetime | None
    finalized_at: datetime | None
    created_at: datetime
    model_config = {"from_attributes": True}

    @field_validator("merkle_leaves", mode="before")
    @classmethod
    def _parse_merkle_leaves(cls, v: Any) -> list[str] | None:
        if isinstance(v, str):
            return json.loads(v)
        return v


class RoundArtifactRefOut(BaseModel):
    update_id: str
    client_id: str
    artifact_id: str
    artifact_hash: str
    storage_uri: str | None = None
    ipfs_cid: str | None = None


class MerkleProofStepOut(BaseModel):
    sibling_hex: str
    is_left: bool


class MerkleProofOut(BaseModel):
    round_id: str
    client_id: str
    leaf_hash: str
    merkle_root: str
    proof: list[MerkleProofStepOut]
    verified: bool
