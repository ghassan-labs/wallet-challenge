from tests.conftest import auth, credit, error_code, promote_to_support, register


def _make_support(client, settings, handle="agent"):
    data = register(client, handle)
    promote_to_support(settings, client, handle)
    return data["token"]


def test_support_can_look_up_user_and_history(client, settings):
    token_user = register(client, "customer")["token"]
    credit(client, token_user, 2_500)
    support_token = _make_support(client, settings)

    profile = client.get("/support/users/customer", headers=auth(support_token))
    assert profile.status_code == 200
    body = profile.json()
    assert body["user"]["handle"] == "customer"
    assert body["wallet"]["balance_cents"] == 2_500

    history = client.get(
        "/support/users/customer/transactions", headers=auth(support_token)
    )
    assert history.status_code == 200
    assert history.json()["balance_cents"] == 2_500
    assert len(history.json()["transactions"]) == 1


def test_support_lookup_unknown_handle(client, settings):
    support_token = _make_support(client, settings)
    response = client.get("/support/users/nobody", headers=auth(support_token))
    assert response.status_code == 404


def test_support_never_sees_credential_material(client, settings):
    register(client, "sensitive")
    support_token = _make_support(client, settings)
    profile = client.get("/support/users/sensitive", headers=auth(support_token))
    blob = profile.text
    assert "password" not in blob
    assert "hash" not in blob
    assert "token" not in blob


def test_regular_users_cannot_use_support_endpoints(client, settings):
    register(client, "somebody")
    token = register(client, "regular")["token"]
    for path in ("/support/users/somebody", "/support/users/somebody/transactions"):
        response = client.get(path, headers=auth(token))
        assert response.status_code == 403
        assert error_code(response) == "FORBIDDEN"


def test_support_endpoints_require_auth(client):
    assert client.get("/support/users/x").status_code == 401


def test_support_has_no_way_to_move_money_for_others(client, settings):
    """Support's only endpoints are read-only; transfers always debit the
    authenticated caller's own wallet, never the looked-up user's."""
    token_user = register(client, "mark")["token"]
    credit(client, token_user, 5_000)
    support_token = _make_support(client, settings)
    register(client, "accomplice")

    # A transfer issued by support moves support's own (empty) wallet...
    response = client.post(
        "/transfers",
        json={"recipient_handle": "accomplice", "amount_cents": 5_000},
        headers={**auth(support_token), "Idempotency-Key": "k"},
    )
    assert error_code(response) == "INSUFFICIENT_FUNDS"
    # ...and the customer's balance is untouched.
    balance = client.get("/wallet", headers=auth(token_user)).json()["balance_cents"]
    assert balance == 5_000
