"""Support endpoints: read-only lookups for dispute handling.

Support can see a user's profile (never credential material) and their
transaction history. There is no support endpoint that moves money.
"""
from fastapi import APIRouter, Depends

from app import db
from app.deps import support_user
from app.errors import NotFound
from app.services import history
from app.services.accounts import AuthUser

router = APIRouter(prefix="/support", tags=["support"])


def _lookup(handle: str) -> dict:
    with db.transaction() as conn:
        row = db.fetch_one(
            conn,
            """
            SELECT u.id, u.email, u.handle, u.role, u.created_at,
                   w.id AS wallet_id, w.currency, w.balance_cents
            FROM users u JOIN wallets w ON w.user_id = u.id
            WHERE u.handle = %s
            """,
            (handle,),
        )
    if row is None:
        raise NotFound("No user with that handle.")
    return row


@router.get("/users/{handle}")
def get_user(handle: str, _auth: AuthUser = Depends(support_user)):
    row = _lookup(handle)
    return {
        "user": {
            "id": str(row["id"]),
            "email": row["email"],
            "handle": row["handle"],
            "role": row["role"],
            "created_at": row["created_at"].isoformat(),
        },
        "wallet": {
            "id": str(row["wallet_id"]),
            "currency": row["currency"].strip(),
            "balance_cents": row["balance_cents"],
        },
    }


@router.get("/users/{handle}/transactions")
def get_user_transactions(
    handle: str,
    limit: int | None = None,
    cursor: str | None = None,
    _auth: AuthUser = Depends(support_user),
):
    row = _lookup(handle)
    return history.get_history(str(row["wallet_id"]), limit, cursor)
