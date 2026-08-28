"""Concurrency tests for the money-movement core.

These run the transfer service in real threads against the real database,
because the guarantees under test (row locks, transactional idempotency)
are database-level behaviour.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import psycopg

from app.errors import InsufficientFunds
from app.schemas import TransferRequest
from app.services.accounts import AuthUser
from app.services.transfers import create_transfer
from tests.conftest import credit, register


def _auth_user(data: dict) -> AuthUser:
    return AuthUser(
        user_id=data["user"]["id"],
        email=data["user"]["email"],
        handle=data["user"]["handle"],
        role=data["user"]["role"],
        wallet_id=data["wallet"]["id"],
    )


def _balances(settings, *wallet_ids) -> list[int]:
    with psycopg.connect(settings.database_url) as conn:
        return [
            conn.execute(
                "SELECT balance_cents FROM wallets WHERE id = %s", (wid,)
            ).fetchone()[0]
            for wid in wallet_ids
        ]


def _ledger_sum(settings, wallet_id) -> int:
    with psycopg.connect(settings.database_url) as conn:
        return conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM ledger_entries WHERE wallet_id = %s",
            (wallet_id,),
        ).fetchone()[0]


def test_concurrent_transfers_never_create_or_lose_money(client, settings):
    """10 concurrent 200-cent transfers from a 1000-cent wallet: exactly 5
    may succeed; totals must be conserved and the sender never negative."""
    a = register(client, "conc_a")
    b = register(client, "conc_b")
    credit(client, a["token"], 1_000)
    sender = _auth_user(a)

    request = TransferRequest(recipient_handle="conc_b", amount_cents=200)
    outcomes: list[str] = []

    def attempt(i: int) -> str:
        try:
            create_transfer(sender, request, f"key-{i}")
            return "ok"
        except InsufficientFunds:
            return "insufficient"

    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(attempt, range(10)))

    assert outcomes.count("ok") == 5
    assert outcomes.count("insufficient") == 5
    balance_a, balance_b = _balances(settings, a["wallet"]["id"], b["wallet"]["id"])
    assert balance_a == 0
    assert balance_b == 1_000
    assert _ledger_sum(settings, a["wallet"]["id"]) == 0  # +1000 topup, -1000 out
    assert _ledger_sum(settings, b["wallet"]["id"]) == 1_000


def test_concurrent_retries_with_same_key_execute_once(client, settings):
    """Simultaneous duplicates of one request (client retry storm) must
    move money exactly once and all receive the same response."""
    a = register(client, "dup_a")
    b = register(client, "dup_b")
    credit(client, a["token"], 1_000)
    sender = _auth_user(a)
    request = TransferRequest(recipient_handle="dup_b", amount_cents=300)

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(
            pool.map(lambda _: create_transfer(sender, request, "one-key"), range(5))
        )

    statuses = {status for status, _ in results}
    # jsonb storage does not preserve key order, so compare canonically.
    bodies = {json.dumps(body, sort_keys=True) for _, body in results}
    assert statuses == {201}
    assert len(bodies) == 1  # everyone saw the same stored response
    balance_a, balance_b = _balances(settings, a["wallet"]["id"], b["wallet"]["id"])
    assert balance_a == 700
    assert balance_b == 300


def test_opposite_direction_transfers_do_not_deadlock(client, settings):
    """A->B and B->A running concurrently: ordered locking must prevent
    deadlock, and totals must be conserved."""
    a = register(client, "ping")
    b = register(client, "pong")
    credit(client, a["token"], 5_000, key="seed-a")
    credit(client, b["token"], 5_000, key="seed-b")
    user_a, user_b = _auth_user(a), _auth_user(b)

    def a_to_b(i: int):
        create_transfer(
            user_a, TransferRequest(recipient_handle="pong", amount_cents=100), f"ab-{i}"
        )

    def b_to_a(i: int):
        create_transfer(
            user_b, TransferRequest(recipient_handle="ping", amount_cents=100), f"ba-{i}"
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(a_to_b, i) for i in range(10)]
        futures += [pool.submit(b_to_a, i) for i in range(10)]
        for future in futures:
            future.result(timeout=20)  # raises on deadlock/timeout

    balance_a, balance_b = _balances(settings, a["wallet"]["id"], b["wallet"]["id"])
    assert balance_a == 5_000
    assert balance_b == 5_000
    # Ledger and balance agree for both wallets.
    assert _ledger_sum(settings, a["wallet"]["id"]) == balance_a
    assert _ledger_sum(settings, b["wallet"]["id"]) == balance_b
