from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from apps.api.api.db.session import get_db
from apps.api.api.schemas.blockchain import BlockchainTxOut, BlockchainTxPublicOut
from apps.api.api.schemas.common import APIResponse
from apps.api.api.security.auth import AuthContext, require_permission
from apps.api.api.services.blockchain_service import BlockchainTxService

router = APIRouter(prefix="/blockchain", tags=["Blockchain"])


class TxCreate(BaseModel):
    id: str
    contract_name: str
    function_name: str
    entity_id: str = None
    entity_type: str = None
    tx_hash: str = None
    status: str = "PENDING"


class TxConfirm(BaseModel):
    tx_hash: str


class TxFail(BaseModel):
    error: str


def get_service(db: Session = Depends(get_db)) -> BlockchainTxService:  # noqa: B008
    return BlockchainTxService(db)


@router.get(
    "/transactions",
    response_model=APIResponse[list[BlockchainTxOut]],
    dependencies=[Depends(require_permission("admin"))],
)
def list_transactions(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    service: BlockchainTxService = Depends(get_service),  # noqa: B008
):  # noqa: B008
    return APIResponse(data=service.list_all(skip=skip, limit=limit))


def require_unscoped_read(
    context: AuthContext = Depends(require_permission("read")),  # noqa: B008
) -> AuthContext:
    """Transactions are not tenant-scoped, so only keys valid for all federations may list them."""
    if "*" not in context.federations:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permission")
    return context


@router.get(
    "/transactions/public",
    response_model=APIResponse[list[BlockchainTxPublicOut]],
    dependencies=[Depends(require_unscoped_read)],
)
def list_transactions_public(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    service: BlockchainTxService = Depends(get_service),  # noqa: B008
):  # noqa: B008
    return APIResponse(data=service.list_all(skip=skip, limit=limit))


@router.post(
    "/transactions",
    response_model=APIResponse[BlockchainTxOut],
    dependencies=[Depends(require_permission("admin"))],
)
def record_tx(payload: TxCreate, service: BlockchainTxService = Depends(get_service)):  # noqa: B008
    tx = service.record(
        id=payload.id,
        contract_name=payload.contract_name,
        function_name=payload.function_name,
        entity_id=payload.entity_id,
        entity_type=payload.entity_type,
        tx_hash=payload.tx_hash,
        status=payload.status,
    )
    return APIResponse(data=tx)


@router.put(
    "/transactions/{tx_id}/fail",
    response_model=APIResponse[BlockchainTxOut],
    dependencies=[Depends(require_permission("admin"))],
)
def fail_tx(tx_id: str, payload: TxFail, service: BlockchainTxService = Depends(get_service)):  # noqa: B008
    tx = service.fail(tx_id, payload.error)
    return APIResponse(data=tx)


@router.post(
    "/transactions/{tx_id}/retry",
    response_model=APIResponse[BlockchainTxOut],
    dependencies=[Depends(require_permission("admin"))],
)
def retry_dead_letter_tx(tx_id: str, service: BlockchainTxService = Depends(get_service)):  # noqa: B008
    """Admin-only dead-letter retry endpoint for failed/reverted transactions."""
    tx = service.get_or_404(tx_id)
    tx.status = "PENDING"
    tx.error_message = None
    return APIResponse(data=service.repo.save(tx))
