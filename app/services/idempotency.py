"""Idempotency for money-writing endpoints (client retry safety).

Strategy: the idempotency row is inserted (with a placeholder response)
inside the SAME database transaction that performs the operation, and the
stored response is filled in just before commit. Consequences:

- A concurrent duplicate request blocks on the primary-key insert until
  the first transaction finishes, then hits a unique violation, rolls
  back all of its own work, and returns the response the first request
  stored. Money can never move twice for one key.
- If the first attempt fails (rolled back), the key is not consumed and a
  retry re-executes the operation — which is what a mobile client wants
  after a failed-looking request.
- Reusing a key with a different request body is rejected
  (IDEMPOTENCY_KEY_CONFLICT) by comparing a hash of the canonical body.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

import psycopg
import psycopg.errors
from psycopg.types.json import Jsonb

from app import db
from app.errors import IdempotencyKeyConflict, IdempotencyKeyRequired

Result = tuple[int, dict[str, Any]]  # (http status, response body)


def request_hash(body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def require_key(key: str | None) -> str:
    if not key or not key.strip():
        raise IdempotencyKeyRequired()
    if len(key) > 200:
        raise IdempotencyKeyConflict("Idempotency-Key is too long (max 200 chars).")
    return key.strip()


def run(
    user_id: str,
    endpoint: str,
    key: str,
    body: dict[str, Any],
    operation: Callable[[psycopg.Connection], Result],
) -> tuple[Result, bool]:
    """Execute `operation` exactly once per (user, endpoint, key).

    Returns ((status, body), fresh) where fresh is False when a stored
    response from a previous execution was returned instead.
    """
    req_hash = request_hash(body)

    stored = _fetch_stored(user_id, endpoint, key)
    if stored is not None:
        return _replay(stored, req_hash), False

    try:
        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO idempotency_keys
                    (user_id, endpoint, key, request_hash, response_status, response_body)
                VALUES (%s, %s, %s, %s, 0, '{}'::jsonb)
                """,
                (user_id, endpoint, key, req_hash),
            )
            status, response = operation(conn)
            conn.execute(
                """
                UPDATE idempotency_keys
                SET response_status = %s, response_body = %s
                WHERE user_id = %s AND endpoint = %s AND key = %s
                """,
                (status, Jsonb(response), user_id, endpoint, key),
            )
            return (status, response), True
    except psycopg.errors.UniqueViolation:
        # A concurrent duplicate committed first; return its response.
        stored = _fetch_stored(user_id, endpoint, key)
        if stored is None:  # pragma: no cover - defensive
            raise
        return _replay(stored, req_hash), False


def _fetch_stored(user_id: str, endpoint: str, key: str) -> dict | None:
    with db.transaction() as conn:
        return db.fetch_one(
            conn,
            """
            SELECT request_hash, response_status, response_body
            FROM idempotency_keys
            WHERE user_id = %s AND endpoint = %s AND key = %s
            """,
            (user_id, endpoint, key),
        )


def _replay(stored: dict, req_hash: str) -> Result:
    if stored["request_hash"] != req_hash:
        raise IdempotencyKeyConflict()
    return stored["response_status"], stored["response_body"]
