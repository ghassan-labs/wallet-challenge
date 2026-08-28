from tests.conftest import register


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_reports_dependencies(client):
    response = client.get("/readyz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"] == {"postgres": "ok", "redis": "ok"}


def test_request_id_header_present_and_echoed(client):
    response = client.get("/healthz", headers={"X-Request-ID": "req-abc-123"})
    assert response.headers["X-Request-ID"] == "req-abc-123"
    response = client.get("/healthz")
    assert len(response.headers["X-Request-ID"]) == 32  # generated


def test_error_shape_is_structured(client):
    response = client.get("/transactions")  # unauthenticated
    assert response.status_code == 401
    body = response.json()
    assert body["error"]["code"] == "UNAUTHENTICATED"
    assert "message" in body["error"]


def test_registration_gives_wallet(client):
    data = register(client, "walletcheck")
    assert data["wallet"]["currency"] == "USD"
    assert data["wallet"]["balance_cents"] == 0
