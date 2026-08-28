"""Transaction history — the hottest read path.

Design for the read load:
- one round trip inside a REPEATABLE READ transaction, so the returned
  balance and entries come from the same snapshot and always agree;
- keyset pagination on the ledger's bigint id (newest first) backed by the
  (wallet_id, id DESC) index — cost stays flat regardless of page depth,
  unlike OFFSET pagination.
"""
from __future__ import annotations

from app import db
from app.errors import ValidationApiError

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def get_history(wallet_id: str, limit: int | None, cursor: str | None) -> dict:
    limit = _parse_limit(limit)
    cursor_id = _parse_cursor(cursor)

    with db.transaction(isolation="REPEATABLE READ") as conn:
        wallet = db.fetch_one(
            conn,
            "SELECT balance_cents, currency FROM wallets WHERE id = %s",
            (wallet_id,),
        )
        rows = db.fetch_all(
            conn,
            """
            SELECT id, kind, amount_cents, balance_after_cents,
                   transfer_id, topup_id, counterparty_handle, created_at
            FROM ledger_entries
            WHERE wallet_id = %s AND (%s::bigint IS NULL OR id < %s)
            ORDER BY id DESC
            LIMIT %s
            """,
            (wallet_id, cursor_id, cursor_id, limit + 1),
        )

    has_more = len(rows) > limit
    rows = rows[:limit]
    return {
        "balance_cents": wallet["balance_cents"],
        "currency": wallet["currency"].strip(),
        "transactions": [_public_entry(r) for r in rows],
        "next_cursor": str(rows[-1]["id"]) if has_more and rows else None,
    }


def _public_entry(row: dict) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "amount_cents": row["amount_cents"],
        "balance_after_cents": row["balance_after_cents"],
        "transfer_id": str(row["transfer_id"]) if row["transfer_id"] else None,
        "topup_id": str(row["topup_id"]) if row["topup_id"] else None,
        "counterparty_handle": row["counterparty_handle"],
        "created_at": row["created_at"].isoformat(),
    }


def _parse_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    if limit < 1 or limit > MAX_LIMIT:
        raise ValidationApiError(f"limit must be between 1 and {MAX_LIMIT}.")
    return limit


def _parse_cursor(cursor: str | None) -> int | None:
    if cursor is None or cursor == "":
        return None
    try:
        value = int(cursor)
    except ValueError:
        raise ValidationApiError("Invalid cursor.") from None
    if value < 1:
        raise ValidationApiError("Invalid cursor.")
    return value
