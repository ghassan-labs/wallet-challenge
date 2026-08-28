import json

from app import mock_provider
from tests.conftest import auth, error_code, register, signed_webhook


def _balance(client, token) -> int:
    return client.get("/wallet", headers=auth(token)).json()["balance_cents"]


def test_topup_happy_path(client):
    token = register(client, "topper")["token"]
    response = client.post(
        "/wallet/topups",
        json={"amount_cents": 5_000},
        headers={**auth(token), "Idempotency-Key": "t1"},
    )
    assert response.status_code == 202
    topup = response.json()["topup"]
    assert topup["status"] == "pending"
    assert _balance(client, token) == 0  # nothing credited before the callback

    webhook = signed_webhook(client, topup["id"], 5_000)
    assert webhook.status_code == 200
    assert webhook.json()["status"] == "completed"
    assert _balance(client, token) == 5_000

    status = client.get(f"/wallet/topups/{topup['id']}", headers=auth(token))
    assert status.json()["topup"]["status"] == "completed"


def test_webhook_replay_does_not_double_credit(client):
    token = register(client, "replay")["token"]
    response = client.post(
        "/wallet/topups",
        json={"amount_cents": 1_000},
        headers={**auth(token), "Idempotency-Key": "t1"},
    )
    topup_id = response.json()["topup"]["id"]
    assert signed_webhook(client, topup_id, 1_000).status_code == 200
    # Provider retries the callback (network flake on its side).
    replay = signed_webhook(client, topup_id, 1_000)
    assert replay.status_code == 200
    assert _balance(client, token) == 1_000


def test_topup_creation_is_idempotent(client):
    token = register(client, "retrier")["token"]
    headers = {**auth(token), "Idempotency-Key": "same-key"}
    first = client.post("/wallet/topups", json={"amount_cents": 2_000}, headers=headers)
    second = client.post("/wallet/topups", json={"amount_cents": 2_000}, headers=headers)
    assert first.status_code == second.status_code == 202
    assert first.json()["topup"]["id"] == second.json()["topup"]["id"]

    # Only one pending top-up exists, so confirming credits exactly once.
    signed_webhook(client, first.json()["topup"]["id"], 2_000)
    assert _balance(client, token) == 2_000


def test_topup_requires_idempotency_key(client):
    token = register(client, "nokey")["token"]
    response = client.post(
        "/wallet/topups", json={"amount_cents": 2_000}, headers=auth(token)
    )
    assert response.status_code == 400
    assert error_code(response) == "IDEMPOTENCY_KEY_REQUIRED"


def test_webhook_bad_signature_rejected(client):
    token = register(client, "sigcheck")["token"]
    response = client.post(
        "/wallet/topups",
        json={"amount_cents": 1_000},
        headers={**auth(token), "Idempotency-Key": "t1"},
    )
    topup_id = response.json()["topup"]["id"]
    bad = signed_webhook(client, topup_id, 1_000, secret="wrong-secret")
    assert bad.status_code == 401
    assert error_code(bad) == "INVALID_SIGNATURE"
    assert _balance(client, token) == 0


def test_webhook_unsigned_rejected(client):
    body = json.dumps({"anything": 1}).encode()
    response = client.post(
        "/webhooks/payments", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 401


def test_declined_topup_marks_failed_and_credits_nothing(client):
    token = register(client, "declined")["token"]
    response = client.post(
        "/wallet/topups",
        json={"amount_cents": 666},
        headers={**auth(token), "Idempotency-Key": "t1"},
    )
    topup_id = response.json()["topup"]["id"]
    webhook = signed_webhook(client, topup_id, 666, status="failed")
    assert webhook.status_code == 200
    assert webhook.json()["status"] == "failed"
    assert _balance(client, token) == 0
    status = client.get(f"/wallet/topups/{topup_id}", headers=auth(token))
    assert status.json()["topup"]["status"] == "failed"


def test_webhook_amount_mismatch_rejected(client):
    token = register(client, "mismatch")["token"]
    response = client.post(
        "/wallet/topups",
        json={"amount_cents": 1_000},
        headers={**auth(token), "Idempotency-Key": "t1"},
    )
    topup_id = response.json()["topup"]["id"]
    bad = signed_webhook(client, topup_id, 999_999)
    assert bad.status_code == 422
    assert _balance(client, token) == 0


def test_topup_minimum_amount(client):
    token = register(client, "tiny")["token"]
    response = client.post(
        "/wallet/topups",
        json={"amount_cents": 99},
        headers={**auth(token), "Idempotency-Key": "t1"},
    )
    assert response.status_code == 422
    assert error_code(response) == "AMOUNT_TOO_SMALL"


def test_users_cannot_read_others_topups(client):
    token_a = register(client, "owner")["token"]
    token_b = register(client, "intruder")["token"]
    response = client.post(
        "/wallet/topups",
        json={"amount_cents": 1_000},
        headers={**auth(token_a), "Idempotency-Key": "t1"},
    )
    topup_id = response.json()["topup"]["id"]
    other = client.get(f"/wallet/topups/{topup_id}", headers=auth(token_b))
    assert other.status_code == 404


def test_mock_provider_signing_roundtrip():
    body = b'{"x": 1}'
    signature = mock_provider.sign(body, "secret")
    assert mock_provider.verify(body, "secret", signature)
    assert not mock_provider.verify(body, "secret", signature[:-1] + "0")
    assert not mock_provider.verify(b'{"x": 2}', "secret", signature)
