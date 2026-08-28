from tests.conftest import auth, credit, register


def test_history_newest_first_with_matching_balance(client):
    token = register(client, "reader")["token"]
    register(client, "peer")
    credit(client, token, 10_000)
    for i in range(3):
        client.post(
            "/transfers",
            json={"recipient_handle": "peer", "amount_cents": 1_000},
            headers={**auth(token), "Idempotency-Key": f"k{i}"},
        )

    body = client.get("/transactions", headers=auth(token)).json()
    assert body["currency"] == "USD"
    assert body["balance_cents"] == 7_000

    entries = body["transactions"]
    assert len(entries) == 4  # 1 topup + 3 transfers out
    ids = [e["id"] for e in entries]
    assert ids == sorted(ids, reverse=True)  # newest first
    # The shown balance always matches the transactions.
    assert entries[0]["balance_after_cents"] == body["balance_cents"]
    assert sum(e["amount_cents"] for e in entries) == body["balance_cents"]


def test_pagination_walks_all_entries_without_gaps(client):
    token = register(client, "pager")["token"]
    for i in range(5):
        credit(client, token, 1_000, key=f"seed-{i}")

    collected = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = client.get("/transactions", params=params, headers=auth(token)).json()
        collected.extend(e["id"] for e in body["transactions"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert pages == 3  # 2 + 2 + 1
    assert len(collected) == 5
    assert len(set(collected)) == 5
    assert collected == sorted(collected, reverse=True)


def test_empty_history(client):
    token = register(client, "empty")["token"]
    body = client.get("/transactions", headers=auth(token)).json()
    assert body == {
        "balance_cents": 0,
        "currency": "USD",
        "transactions": [],
        "next_cursor": None,
    }


def test_invalid_pagination_params(client):
    token = register(client, "badpage")["token"]
    assert client.get(
        "/transactions", params={"limit": 0}, headers=auth(token)
    ).status_code == 422
    assert client.get(
        "/transactions", params={"limit": 101}, headers=auth(token)
    ).status_code == 422
    assert client.get(
        "/transactions", params={"cursor": "abc"}, headers=auth(token)
    ).status_code == 422


def test_users_only_see_their_own_history(client):
    token_a = register(client, "private")["token"]
    token_b = register(client, "nosy")["token"]
    credit(client, token_a, 3_000)

    body_b = client.get("/transactions", headers=auth(token_b)).json()
    assert body_b["transactions"] == []
    assert body_b["balance_cents"] == 0
