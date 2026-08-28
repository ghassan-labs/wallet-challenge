from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse

from app import db, mock_provider
from app.deps import current_user
from app.schemas import TopupRequest, TransferRequest
from app.services import history, topups, transfers
from app.services.accounts import AuthUser

router = APIRouter(tags=["wallet"])


@router.get("/wallet")
def get_wallet(auth: AuthUser = Depends(current_user)):
    with db.transaction() as conn:
        wallet = db.fetch_one(
            conn,
            "SELECT id, balance_cents, currency FROM wallets WHERE id = %s",
            (auth.wallet_id,),
        )
    return {
        "id": str(wallet["id"]),
        "currency": wallet["currency"].strip(),
        "balance_cents": wallet["balance_cents"],
    }


@router.post("/wallet/topups")
def create_topup(
    body: TopupRequest,
    auth: AuthUser = Depends(current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    (status, response), fresh = topups.create_topup(auth, body, idempotency_key)
    if fresh:
        mock_provider.schedule_callback(
            response["topup"]["id"], body.amount_cents
        )
    return JSONResponse(status_code=status, content=response)


@router.get("/wallet/topups/{topup_id}")
def get_topup(topup_id: str, auth: AuthUser = Depends(current_user)):
    return topups.get_topup(auth, topup_id)


@router.post("/transfers")
def create_transfer(
    body: TransferRequest,
    auth: AuthUser = Depends(current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    status, response = transfers.create_transfer(auth, body, idempotency_key)
    return JSONResponse(status_code=status, content=response)


@router.get("/transactions")
def list_transactions(
    limit: int | None = None,
    cursor: str | None = None,
    auth: AuthUser = Depends(current_user),
):
    return history.get_history(auth.wallet_id, limit, cursor)
