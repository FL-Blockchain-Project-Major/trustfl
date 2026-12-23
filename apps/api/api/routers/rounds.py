from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.api.db.session import get_db
from apps.api.api.schemas.common import APIResponse
from apps.api.api.schemas.rounds import (
    MerkleProofOut,
    RoundArtifactRefOut,
    RoundCreate,
    RoundOut,
    RoundStatusUpdate,
)
from apps.api.api.security.auth import AuthContext, require_permission
from apps.api.api.services.round_service import RoundService

router = APIRouter(prefix="/rounds", tags=["Rounds"])


def get_service(db: Session = Depends(get_db)) -> RoundService:  # noqa: B008
    return RoundService(db)


@router.post("/", response_model=APIResponse[RoundOut])
def create_round(
    payload: RoundCreate,
    context: AuthContext = Depends(require_permission("write")),  # noqa: B008
    service: RoundService = Depends(get_service),  # noqa: B008
):  # noqa: B008
    rnd = service.create(payload, context)
    return APIResponse(data=rnd)


@router.get("/federation/{federation_id}", response_model=APIResponse[list[RoundOut]])
def list_rounds(
    federation_id: str,
    context: AuthContext = Depends(require_permission("read")),  # noqa: B008
    service: RoundService = Depends(get_service),  # noqa: B008
):  # noqa: B008
    rnds = service.list_by_federation(federation_id, context)
    return APIResponse(data=rnds)


@router.get("/{round_id}", response_model=APIResponse[RoundOut])
def get_round(
    round_id: str,
    context: AuthContext = Depends(require_permission("read")),  # noqa: B008
    service: RoundService = Depends(get_service),  # noqa: B008
):  # noqa: B008
    rnd = service.get_for_context(round_id, context)
    return APIResponse(data=rnd)


@router.get("/{round_id}/updates/{client_id}/proof", response_model=APIResponse[MerkleProofOut])
def get_update_proof(
    round_id: str,
    client_id: str,
    context: AuthContext = Depends(require_permission("read")),  # noqa: B008
    service: RoundService = Depends(get_service),  # noqa: B008
):  # noqa: B008
    proof = service.get_update_proof(round_id, client_id, context)
    return APIResponse(data=proof)


@router.get("/{round_id}/artifacts", response_model=APIResponse[list[RoundArtifactRefOut]])
def get_round_artifacts(
    round_id: str,
    context: AuthContext = Depends(require_permission("read")),  # noqa: B008
    service: RoundService = Depends(get_service),  # noqa: B008
):  # noqa: B008
    artifacts = service.get_round_artifacts(round_id, context)
    return APIResponse(data=artifacts)


@router.put(
    "/{round_id}/status",
    response_model=APIResponse[RoundOut],
    dependencies=[Depends(require_permission("admin"))],
)
def update_round_status(
    round_id: str,
    payload: RoundStatusUpdate,
    service: RoundService = Depends(get_service),  # noqa: B008
):  # noqa: B008
    rnd = service.update_status(round_id, payload)
    return APIResponse(data=rnd)
