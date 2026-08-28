"""Test fixtures.

The suite runs against real PostgreSQL and Redis (docker-compose.test.yml)
because the correctness we care about — row locking, transactional
idempotency, constraint enforcement — lives in the database.

MOCK_PROVIDER_MODE=manual: tests fire the payment webhook themselves with
the same signing helper the mock provider uses.
"""
from __future__ import annotations

import json

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import mock_provider
from app.config import get_settings
from app.main import app
from app.redis_client import get_redis
from scripts.migrate import apply_migrations

ALL_TABLES = (
    "ledger_entries",
    "idempotency_keys",
    "transfers",
    "topups",
    "sessions",
    "wallets",
    "users",
)


@pytest.fixture(scope="session")
def settings():
    s = get_settings()
    assert s.app_env == "test", "tests must run with APP_ENV=test"
    return s


@pytest.fixture(scope="session")
def client(settings):
    # Fresh schema from the real migration files on every run: this also
    # proves migrations work against a clean database.
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    applied = apply_migrations(settings.database_url)
    assert applied, "expected at least one migration to apply on a clean database"
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_state(client, settings):
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {', '.join(ALL_TABLES)} RESTART IDENTITY CASCADE")
    get_redis().flushdb()
    yield


# ---------------------------------------------------------------- helpers


def register(client: TestClient, handle: str, password: str = "correct-horse-9") -> dict:
    """Registers a user; returns {user, wallet, token}."""
    response = client.post(
        "/auth/register",
        json={"email": f"{handle}@example.com", "handle": handle, "password": password},
    )
    assert response.status_code == 201, response.text
    return response.json()


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def signed_webhook(
    client: TestClient,
    topup_id: str,
    amount_cents: int,
    status: str = "succeeded",
    provider_ref: str | None = None,
    secret: str | None = None,
):
    payload = {
        "provider_ref": provider_ref or f"mock-{topup_id}",
        "topup_id": topup_id,
        "status": status,
        "amount_cents": amount_cents,
    }
    body = json.dumps(payload).encode()
    signature = mock_provider.sign(
        body, secret if secret is not None else get_settings().payment_provider_secret
    )
    return client.post(
        "/webhooks/payments",
        content=body,
        headers={
            "Content-Type": "application/json",
            mock_provider.SIGNATURE_HEADER: signature,
        },
    )


def credit(client: TestClient, token: str, amount_cents: int, key: str = "seed-topup") -> str:
    """Create a top-up and confirm it via the webhook; returns the topup id."""
    response = client.post(
        "/wallet/topups",
        json={"amount_cents": amount_cents},
        headers={**auth(token), "Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    topup_id = response.json()["topup"]["id"]
    webhook = signed_webhook(client, topup_id, amount_cents)
    assert webhook.status_code == 200, webhook.text
    return topup_id


def error_code(response) -> str:
    return response.json()["error"]["code"]


def promote_to_support(settings, client: TestClient, handle: str) -> None:
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("UPDATE users SET role = 'support' WHERE handle = %s", (handle,))
    # The session cache may still hold the old role for its short TTL;
    # clear it, as an operator promotion would simply wait it out.
    get_redis().flushdb()
