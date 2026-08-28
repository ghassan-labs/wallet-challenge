"""Transfers — the core money movement.

Correctness approach (see README for the full discussion):
- one database transaction per transfer;
- both wallet rows locked with SELECT ... FOR UPDATE, always in ascending
  wallet-id order so two opposite transfers cannot deadlock;
- balance checked under the lock; wallets carry CHECK (balance >= 0) as a
  last line of defence;
- balances and the append-only ledger entries are written in the same
  transaction, so balance always equals the sum of the ledger;
- idempotency keys make client retries safe (see idempotency.py).
"""
from __future__ import annotations

import logging

from app import db
from app.errors import (
    AmountTooSmall,
    InsufficientFunds,
    RecipientNotFound,
    SelfTransfer,
)
from app.schemas import MIN_AMOUNT_CENTS, TransferRequest
from app.services import idempotency
from app.services.accounts import AuthUser

log = logging.getLogger("transfers")

ENDPOINT = "POST /transfers"


def create_transfer(
    auth: AuthUser, req: TransferRequest, idempotency_key: str | None
) -> idempotency.Result:
    key = idempotency.require_key(idempotency_key)
    if req.amount_cents < MIN_AMOUNT_CENTS:
        raise AmountTooSmall()

    def operation(conn) -> idempotency.Result:
        recipient = db.fetch_one(
            conn,
            """
            SELECT u.id AS user_id, u.handle, w.id AS wallet_id
            FROM users u JOIN wallets w ON w.user_id = u.id
            WHERE u.handle = %s
            """,
            (req.recipient_handle,),
        )
        if recipient is None:
            raise RecipientNotFound()
        if str(recipient["user_id"]) == auth.user_id:
            raise SelfTransfer()

        sender_wallet_id = auth.wallet_id
        recipient_wallet_id = str(recipient["wallet_id"])

        # Lock both wallets in a globally consistent order (ascending id)
        # so concurrent opposite-direction transfers cannot deadlock.
        balances: dict[str, int] = {}
        for wallet_id in sorted([sender_wallet_id, recipient_wallet_id]):
            row = db.fetch_one(
                conn,
                "SELECT balance_cents FROM wallets WHERE id = %s FOR UPDATE",
                (wallet_id,),
            )
            balances[wallet_id] = row["balance_cents"]

        if balances[sender_wallet_id] < req.amount_cents:
            raise InsufficientFunds()

        sender_new = balances[sender_wallet_id] - req.amount_cents
        recipient_new = balances[recipient_wallet_id] + req.amount_cents
        conn.execute(
            "UPDATE wallets SET balance_cents = %s WHERE id = %s",
            (sender_new, sender_wallet_id),
        )
        conn.execute(
            "UPDATE wallets SET balance_cents = %s WHERE id = %s",
            (recipient_new, recipient_wallet_id),
        )
        transfer = db.fetch_one(
            conn,
            """
            INSERT INTO transfers (sender_wallet_id, recipient_wallet_id, amount_cents)
            VALUES (%s, %s, %s)
            RETURNING id, created_at
            """,
            (sender_wallet_id, recipient_wallet_id, req.amount_cents),
        )
        conn.execute(
            """
            INSERT INTO ledger_entries
                (wallet_id, kind, amount_cents, balance_after_cents, transfer_id, counterparty_handle)
            VALUES
                (%s, 'transfer_out', %s, %s, %s, %s),
                (%s, 'transfer_in',  %s, %s, %s, %s)
            """,
            (
                sender_wallet_id, -req.amount_cents, sender_new,
                transfer["id"], recipient["handle"],
                recipient_wallet_id, req.amount_cents, recipient_new,
                transfer["id"], auth.handle,
            ),
        )
        body = {
            "transfer": {
                "id": str(transfer["id"]),
                "recipient_handle": recipient["handle"],
                "amount_cents": req.amount_cents,
                "created_at": transfer["created_at"].isoformat(),
            },
            "balance_cents": sender_new,
        }
        return 201, body

    (status, body), fresh = idempotency.run(
        auth.user_id, ENDPOINT, key, req.model_dump(), operation
    )
    if fresh:
        log.info(
            "transfer completed",
            extra={
                "user_id": auth.user_id,
                "transfer_id": body["transfer"]["id"],
                "amount_cents": req.amount_cents,
            },
        )
    else:
        log.info(
            "transfer idempotent replay",
            extra={"user_id": auth.user_id, "idempotency_key": key},
        )
    return status, body
