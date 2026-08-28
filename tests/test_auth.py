from tests.conftest import auth, error_code, register


def test_register_login_logout_flow(client):
    data = register(client, "alice")
    assert data["user"]["handle"] == "alice"
    assert data["user"]["role"] == "user"
    assert "password" not in data["user"] and "password_hash" not in data["user"]

    login = client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "correct-horse-9"},
    )
    assert login.status_code == 200
    token = login.json()["token"]

    me = client.get("/me", headers=auth(token))
    assert me.status_code == 200
    assert me.json()["user"]["handle"] == "alice"

    out = client.post("/auth/logout", headers=auth(token))
    assert out.status_code == 204

    me_after = client.get("/me", headers=auth(token))
    assert me_after.status_code == 401


def test_register_never_returns_credential_material(client):
    data = register(client, "hashcheck")
    blob = str(data)
    assert "password_hash" not in blob
    assert "argon2" not in blob


def test_duplicate_email_and_handle(client):
    register(client, "bob")
    dup_email = client.post(
        "/auth/register",
        json={"email": "bob@example.com", "handle": "other", "password": "longenough1"},
    )
    assert dup_email.status_code == 409
    assert error_code(dup_email) == "EMAIL_TAKEN"

    dup_handle = client.post(
        "/auth/register",
        json={"email": "new@example.com", "handle": "bob", "password": "longenough1"},
    )
    assert dup_handle.status_code == 409
    assert error_code(dup_handle) == "HANDLE_TAKEN"


def test_handle_uniqueness_is_case_insensitive(client):
    register(client, "carol")
    dup = client.post(
        "/auth/register",
        json={"email": "c2@example.com", "handle": "CAROL", "password": "longenough1"},
    )
    assert dup.status_code == 409


def test_wrong_password_rejected(client):
    register(client, "dave")
    bad = client.post(
        "/auth/login", json={"email": "dave@example.com", "password": "wrong-password"}
    )
    assert bad.status_code == 401
    assert error_code(bad) == "INVALID_CREDENTIALS"


def test_unknown_fields_rejected_on_write(client):
    response = client.post(
        "/auth/register",
        json={
            "email": "eve@example.com",
            "handle": "eve",
            "password": "longenough1",
            "role": "support",  # privilege escalation attempt via extra field
        },
    )
    assert response.status_code == 422
    assert error_code(response) == "VALIDATION_ERROR"


def test_short_password_rejected(client):
    response = client.post(
        "/auth/register",
        json={"email": "f@example.com", "handle": "frank", "password": "short"},
    )
    assert response.status_code == 422
    assert error_code(response) == "VALIDATION_ERROR"


def test_invalid_and_missing_tokens(client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_login_rate_limited_after_repeated_failures(client, settings):
    register(client, "grace")
    for _ in range(settings.login_rate_limit_attempts):
        response = client.post(
            "/auth/login", json={"email": "grace@example.com", "password": "wrong-wrong"}
        )
        assert response.status_code == 401
    # Even the correct password is now blocked for this identifier.
    blocked = client.post(
        "/auth/login", json={"email": "grace@example.com", "password": "correct-horse-9"}
    )
    assert blocked.status_code == 429
    assert error_code(blocked) == "RATE_LIMITED"


def test_session_survives_redis_flush(client):
    """Redis is a cache: wiping it must not sign users out."""
    from app.redis_client import get_redis

    token = register(client, "henry")["token"]
    assert client.get("/me", headers=auth(token)).status_code == 200
    get_redis().flushdb()
    assert client.get("/me", headers=auth(token)).status_code == 200
