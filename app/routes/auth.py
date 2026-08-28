from fastapi import APIRouter, Depends, Response

from app import db
from app.deps import current_user
from app.schemas import LoginRequest, RegisterRequest
from app.services import accounts
from app.services.accounts import AuthUser

router = APIRouter(tags=["auth"])


@router.post("/auth/register", status_code=201)
def register(body: RegisterRequest):
    return accounts.register_user(body.email, body.handle, body.password)


@router.post("/auth/login")
def login(body: LoginRequest):
    return accounts.login(body.email, body.password)


@router.post("/auth/logout", status_code=204)
def logout(auth: AuthUser = Depends(current_user)):
    accounts.logout(auth)
    return Response(status_code=204)


@router.get("/me")
def me(auth: AuthUser = Depends(current_user)):
    with db.transaction() as conn:
        wallet = db.fetch_one(
            conn,
            "SELECT balance_cents, currency FROM wallets WHERE id = %s",
            (auth.wallet_id,),
        )
    return {
        "user": {
            "id": auth.user_id,
            "email": auth.email,
            "handle": auth.handle,
            "role": auth.role,
        },
        "wallet": {
            "id": auth.wallet_id,
            "currency": wallet["currency"].strip(),
            "balance_cents": wallet["balance_cents"],
        },
    }
