import json
import logging
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from apps.api.api.db.models import ModelArtifact, Round, RoundStatus, Update, UpdateStatus
from apps.api.api.repositories.federations import FederationRepository
from apps.api.api.repositories.rounds import RoundRepository
from apps.api.api.schemas.rounds import (
    MerkleProofOut,
    MerkleProofStepOut,
    RoundArtifactRefOut,
    RoundCreate,
    RoundStatusUpdate,
)
from apps.api.api.security.auth import AuthContext, require_federation_access
from packages.crypto.trustfl_crypto.merkle import MerkleTree

logger = logging.getLogger(__name__)


class RoundService:
    def __init__(self, db: Session):
        self.repo = RoundRepository(db)
        self.fed_repo = FederationRepository(db)

    def create(self, payload: RoundCreate, context: AuthContext) -> Round:
        require_federation_access(context, payload.federation_id)
        if not self.fed_repo.get(payload.federation_id):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, f"Federation '{payload.federation_id}' not found"
            )
        round_id = f"{payload.federation_id}_round{payload.round_number}"
        if self.repo.get(round_id):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Round {round_id} already exists")
        rnd = Round(
            id=round_id,
            federation_id=payload.federation_id,
            round_number=payload.round_number,
            model_version=payload.model_version,
            started_at=datetime.now(UTC),
            status=RoundStatus.CREATED,
        )
        logger.info("Creating round %s", round_id)
        return self.repo.create(rnd)

    def get_or_404(self, round_id: str) -> Round:
        r = self.repo.get(round_id)
        if not r:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Round '{round_id}' not found")
        return r

    def get_for_context(self, round_id: str, context: AuthContext) -> Round:
        rnd = self.get_or_404(round_id)
        require_federation_access(context, rnd.federation_id)
        return rnd

    def get_update_proof(self, round_id: str, client_id: str, context: AuthContext) -> MerkleProofOut:
        rnd = self.get_for_context(round_id, context)
        if not rnd.merkle_root or not rnd.merkle_leaves:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                f"Merkle commitment not available for round '{round_id}'",
            )
        update = (
            self.repo.db.query(Update)
            .filter(Update.round_id == round_id, Update.client_id == client_id)
            .first()
        )
        if update is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                f"Update for client '{client_id}' in round '{round_id}' not found",
            )
        leaf_hash = str(update.artifact_hash or update.id or update.client_id)
        leaves = json.loads(rnd.merkle_leaves)
        tree = MerkleTree(leaves)
        try:
            proof = tree.get_proof(leaf_hash)
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                f"Leaf '{leaf_hash}' not in round '{round_id}' Merkle tree",
            ) from exc
        verified = tree.root_hex == rnd.merkle_root and MerkleTree.verify_proof(
            leaf_hash, proof, rnd.merkle_root
        )
        return MerkleProofOut(
            round_id=round_id,
            client_id=client_id,
            leaf_hash=leaf_hash,
            merkle_root=rnd.merkle_root,
            proof=[MerkleProofStepOut(sibling_hex=s.sibling_hex, is_left=s.is_left) for s in proof],
            verified=verified,
        )

    def get_round_artifacts(self, round_id: str, context: AuthContext) -> list[RoundArtifactRefOut]:
        self.get_for_context(round_id, context)
        rows = (
            self.repo.db.query(Update, ModelArtifact)
            .join(ModelArtifact, Update.artifact_id == ModelArtifact.id)
            # Only updates that were aggregated are Merkle leaves; rejected or still-pending
            # updates must not appear here or verification would count them.
            .filter(Update.round_id == round_id, Update.status == UpdateStatus.AGGREGATED)
            .order_by(Update.id)
            .all()
        )
        return [
            RoundArtifactRefOut(
                update_id=upd.id,
                client_id=upd.client_id,
                artifact_id=art.id,
                artifact_hash=upd.artifact_hash or art.sha256_hash,
                storage_uri=art.uri,  # ModelArtifact.uri: "ipfs://<cid>" or "file://<path>"
                ipfs_cid=art.uri.removeprefix("ipfs://") if art.uri.startswith("ipfs://") else None,
            )
            for upd, art in rows
        ]

    def list_by_federation(self, federation_id: str, context: AuthContext) -> list[Round]:
        require_federation_access(context, federation_id)
        return self.repo.get_by_federation(federation_id)

    def update_status(self, round_id: str, payload: RoundStatusUpdate) -> Round:
        rnd = self.get_or_404(round_id)
        rnd.status = payload.status
        if payload.global_model_artifact_id:
            rnd.global_model_artifact_id = payload.global_model_artifact_id
        if payload.status == RoundStatus.FINALIZED:
            rnd.finalized_at = datetime.now(UTC)
        logger.info("Updating round %s to status %s", round_id, payload.status)
        return self.repo.save(rnd)
