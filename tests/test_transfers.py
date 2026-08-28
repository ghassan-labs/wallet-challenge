from tests.conftest import auth, credit, error_code, register


def _balance(client, token) -> int:
    return client.get("/wallet", headers=auth(token)).json()["balance_cents"]


def _transfer(client, token, recipient, amount, key):
    return client.post(
        "/transfers",
        json={"recipient_handle": recipient, "amount_cents": amount},
        headers={**auth(token), "Idempotency-Key": key},
    )


def test_transfer_happy_path(client):
    token_a = register(client, "sender")["token"]
    token_b = register(client, "receiver")["token"]
    credit(client, token_a, 10_000)

    response = _transfer(client, token_a, "receiver", 2_500, "x1")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["transfer"]["recipient_handle"] == "receiver"
    assert body["balance_cents"] == 7_500
    assert _balance(client, token_a) == 7_500
    assert _balance(client, token_b) == 2_500


def test_transfer_appears_in_both_histories(client):
    token_a = register(client, "hista")["token"]
    token_b = register(client, "histb")["token"]
    credit(client, token_a, 5_000)
    _transfer(client, token_a, "histb", 1_000, "x1")

    history_a = client.get("/transactions", headers=auth(token_a)).json()
    history_b = client.get("/transactions", headers=auth(token_b)).json()
    out = history_a["transactions"][0]
    incoming = history_b["transactions"][0]
    assert out["kind"] == "transfer_out"
    assert out["amount_cents"] == -1_000
    assert out["counterparty_handle"] == "histb"
    assert incoming["kind"] == "transfer_in"
    assert incoming["amount_cents"] == 1_000
    assert incoming["counterparty_handle"] == "hista"
    assert out["transfer_id"] == incoming["transfer_id"]


def test_insufficient_funds(client):
    token_a = register(client, "poor")["token"]
    register(client, "rich")
    credit(client, token_a, 500)
    response = _transfer(client, token_a, "rich", 600, "x1")
    assert response.status_code == 422
    assert error_code(response) == "INSUFFICIENT_FUNDS"
    assert _balance(client, token_a) == 500


def test_minimum_amount(client):
    token_a = register(client, "minny")["token"]
    register(client, "friend")
    credit(client, token_a, 500)
    response = _transfer(client, token_a, "friend", 99, "x1")
    assert response.status_code == 422
    assert error_code(response) == "AMOUNT_TOO_SMALL"


def test_negative_and_zero_amounts_rejected(client):
    token_a = register(client, "neg")["token"]
    register(client, "friendly")
    for amount in (0, -100):
        response = _transfer(client, token_a, "friendly", amount, f"x{amount}")
        assert response.status_code == 422
        assert error_code(response) == "VALIDATION_ERROR"


def test_self_transfer_rejected(client):
    token = register(client, "selfish")["token"]
    credit(client, token, 1_000)
    response = _transfer(client, token, "selfish", 100, "x1")
    assert response.status_code == 422
    assert error_code(response) == "SELF_TRANSFER"


def test_unknown_recipient(client):
    token = register(client, "lonely")["token"]
    credit(client, token, 1_000)
    response = _transfer(client, token, "ghost", 100, "x1")
    assert response.status_code == 404
    assert error_code(response) == "RECIPIENT_NOT_FOUND"


def test_transfer_requires_idempotency_key(client):
    token = register(client, "keyless")["token"]
    register(client, "target")
    response = client.post(
        "/transfers",
        json={"recipient_handle": "target", "amount_cents": 100},
        headers=auth(token),
    )
    assert response.status_code == 400
    assert error_code(response) == "IDEMPOTENCY_KEY_REQUIRED"


def test_retry_with_same_key_is_idempotent(client):
    """The mobile-retry case: same request replayed must not move money twice."""
    token_a = register(client, "flaky")["token"]
    token_b = register(client, "stable")["token"]
    credit(client, token_a, 1_000)

    first = _transfer(client, token_a, "stable", 400, "retry-key")
    second = _transfer(client, token_a, "stable", 400, "retry-key")
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert _balance(client, token_a) == 600
    assert _balance(client, token_b) == 400


def test_same_key_different_body_conflicts(client):
    token_a = register(client, "reuser")["token"]
    register(client, "victim")
    credit(client, token_a, 1_000)
    assert _transfer(client, token_a, "victim", 400, "k").status_code == 201
    conflict = _transfer(client, token_a, "victim", 500, "k")
    assert conflict.status_code == 409
    assert error_code(conflict) == "IDEMPOTENCY_KEY_CONFLICT"
    assert _balance(client, token_a) == 600


def test_failed_attempt_does_not_burn_the_key(client):
    """A rolled-back attempt must leave the key usable, so the client's
    retry after fixing the problem succeeds."""
    token_a = register(client, "unlucky")["token"]
    register(client, "patient")
    response = _transfer(client, token_a, "patient", 400, "k")
    assert error_code(response) == "INSUFFICIENT_FUNDS"

    credit(client, token_a, 1_000)
    retry = _transfer(client, token_a, "patient", 400, "k")
    assert retry.status_code == 201


def test_unknown_fields_rejected(client):
    token = register(client, "strict")["token"]
    response = client.post(
        "/transfers",
        json={"recipient_handle": "x", "amount_cents": 100, "note": "hi"},
        headers={**auth(token), "Idempotency-Key": "k"},
    )
    assert response.status_code == 422
    assert error_code(response) == "VALIDATION_ERROR"
