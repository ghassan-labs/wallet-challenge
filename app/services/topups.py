"""Top-ups via the (mock) async payment provider.

Flow:
1. POST /wallet/topups creates a `pending` top-up (idempotent per key) and
   asks the provider to charge the user's payment method.
2. The provider later calls POST /webhooks/payments with an HMAC-signed
   payload. Only that webhook credits the wallet — money appears in the
   ledger exactly when the provider confirms.
3. The webhook is idempotent: the top-up row is locked and only the
   pending -> completed transition credits the wallet, so provider
   retries (or replays) cannot double-credit.
"""
from __future__ import annotations

import logging
import uuid

from app import db
from app.errors import AmountTooSmall, NotFound, ValidationApiError
from app.schemas import MIN_AMOUNT_CENTS, TopupRequest, WebhookPayload
from app.services import idempotency
from app.services.accounts import AuthUser

log = logging.getLogger("topups")

ENDPOINT = "POST /wallet/topups"


def create_topup(
    auth: AuthUser, req: TopupRequest, idempotency_key: str | None
) -> tuple[idempotency.Result, bool]:
    """Returns ((status, body), fresh). `fresh` is False for an idempotent
    replay; the caller only notifies the mock provider when fresh."""
    key = idempotency.require_key(idempotency_key)
    if req.amount_cents < MIN_AMOUNT_CENTS:
        raise AmountTooSmall()

    def operation(conn) -> idempotency.Result:
        topup = db.fetch_one(
            conn,
            """
            INSERT INTO topups (wallet_id, amount_cents)
            VALUES (%s, %s)
            RETURNING id, amount_cents, status, created_at
            """,
            (auth.wallet_id, req.amount_cents),
        )
        body = {"topup": _public_topup(topup)}
        return 202, body

    result, fresh = idempotency.run(
        auth.user_id, ENDPOINT, key, req.model_dump(), operation
    )
    if fresh:
        log.info(
            "topup created",
            extra={
                "user_id": auth.user_id,
                "topup_id": result[1]["topup"]["id"],
                "amount_cents": req.amount_cents,
            },
        )
    return result, fresh


def get_topup(auth: AuthUser, topup_id: str) -> dict:
    try:
        uuid.UUID(topup_id)
    except ValueError:
        raise NotFound("Top-up not found.") from None
    with db.transaction() as conn:
        topup = db.fetch_one(
            conn,
            "SELECT id, amount_cents, status, created_at FROM topups WHERE id = %s AND wallet_id = %s",
            (topup_id, auth.wallet_id),
        )
    if topup is None:
        raise NotFound("Top-up not found.")
    return {"topup": _public_topup(topup)}


def process_webhook(payload: WebhookPayload) -> dict:
    """Apply a provider callback. Idempotent per top-up."""
    with db.transaction() as conn:
        topup = db.fetch_one(
            conn,
            """
            SELECT id, wallet_id, amount_cents, status
            FROM topups WHERE id = %s FOR UPDATE
            """,
            (payload.topup_id,),
        )
        if topup is None:
            raise NotFound("Unknown top-up.")
        if topup["status"] != "pending":
            # Provider retry / replay of an already-processed callback.
            log.info(
                "webhook replay ignored",
                extra={"topup_id": str(topup["id"]), "status": topup["status"]},
            )
            return {"status": topup["status"], "topup_id": str(topup["id"])}
        if payload.amount_cents != topup["amount_cents"]:
            raise ValidationApiError(
                "Webhook amount does not match the top-up.",
                details={"expected_amount_cents": topup["amount_cents"]},
            )

        if payload.status == "succeeded":
            wallet = db.fetch_one(
                conn,
                "SELECT balance_cents FROM wallets WHERE id = %s FOR UPDATE",
                (topup["wallet_id"],),
            )
            new_balance = wallet["balance_cents"] + topup["amount_cents"]
            conn.execute(
                "UPDATE wallets SET balance_cents = %s WHERE id = %s",
                (new_balance, topup["wallet_id"]),
            )
            conn.execute(
                """
                INSERT INTO ledger_entries
                    (wallet_id, kind, amount_cents, balance_after_cents, topup_id)
                VALUES (%s, 'topup', %s, %s, %s)
                """,
                (topup["wallet_id"], topup["amount_cents"], new_balance, topup["id"]),
            )
            new_status = "completed"
        else:
            new_status = "failed"

        conn.execute(
            """
            UPDATE topups
            SET status = %s, provider_ref = %s, completed_at = now()
            WHERE id = %s
            """,
            (new_status, payload.provider_ref, topup["id"]),
        )
    log.info(
        "topup %s", new_status,
        extra={"topup_id": str(topup["id"]), "amount_cents": topup["amount_cents"]},
    )
    return {"status": new_status, "topup_id": str(topup["id"])}


def _public_topup(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "amount_cents": row["amount_cents"],
        "status": row["status"],
        "created_at": row["created_at"].isoformat(),
    }
