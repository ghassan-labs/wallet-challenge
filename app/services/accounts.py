"""Accounts, sessions and login rate limiting.

Sessions are opaque bearer tokens stored (hashed) in PostgreSQL — the
source of truth — with a short-TTL Redis cache in front, because every
authenticated request resolves a session. Redis being down only degrades
performance; auth falls back to PostgreSQL.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass

import psycopg.errors

from app import db, security
from app.config import get_settings
from app.errors import EmailTaken, HandleTaken, InvalidCredentials, RateLimited
from app.redis_client import get_redis

log = logging.getLogger("accounts")


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    email: str
    handle: str
    role: str
    wallet_id: str
    token_hash: str | None = None


def register_user(email: str, handle: str, password: str) -> dict:
    """Create a user and their USD wallet atomically; returns user + wallet
    + a fresh session token (so the mobile client is signed in right after
    sign-up)."""
    password_hash = security.hash_password(password)
    try:
        return _register_tx(email, handle, password_hash)
    except psycopg.errors.UniqueViolation as exc:
        # Concurrent duplicate registration lost the race on the unique
        # index; map it to the same client-facing errors as the pre-checks.
        if exc.diag.constraint_name == "users_handle_key":
            raise HandleTaken() from exc
        raise EmailTaken() from exc


def _register_tx(email: str, handle: str, password_hash: str) -> dict:
    with db.transaction() as conn:
        if db.fetch_one(conn, "SELECT 1 FROM users WHERE email = %s", (email,)):
            raise EmailTaken()
        if db.fetch_one(conn, "SELECT 1 FROM users WHERE handle = %s", (handle,)):
            raise HandleTaken()
        user = db.fetch_one(
            conn,
            """
            INSERT INTO users (email, handle, password_hash)
            VALUES (%s, %s, %s)
            RETURNING id, email, handle, role, created_at
            """,
            (email, handle, password_hash),
        )
        wallet = db.fetch_one(
            conn,
            """
            INSERT INTO wallets (user_id) VALUES (%s)
            RETURNING id, currency, balance_cents, created_at
            """,
            (user["id"],),
        )
        token = _create_session(conn, str(user["id"]))
    log.info("user registered", extra={"user_id": str(user["id"]), "handle": handle})
    return {
        "user": _public_user(user),
        "wallet": _public_wallet(wallet),
        "token": token,
    }


def login(email: str, password: str) -> dict:
    _check_login_rate_limit(email)
    with db.transaction() as conn:
        user = db.fetch_one(
            conn,
            """
            SELECT u.id, u.email, u.handle, u.role, u.created_at, u.password_hash,
                   w.id AS wallet_id, w.currency, w.balance_cents,
                   w.created_at AS wallet_created_at
            FROM users u JOIN wallets w ON w.user_id = u.id
            WHERE u.email = %s
            """,
            (email,),
        )
    if user is None or not security.verify_password(user["password_hash"], password):
        _record_failed_login(email)
        raise InvalidCredentials()
    with db.transaction() as conn:
        token = _create_session(conn, str(user["id"]))
    log.info("user logged in", extra={"user_id": str(user["id"])})
    return {
        "user": _public_user(user),
        "wallet": {
            "id": str(user["wallet_id"]),
            "currency": user["currency"].strip(),
            "balance_cents": user["balance_cents"],
        },
        "token": token,
    }


def logout(auth: AuthUser) -> None:
    with db.transaction() as conn:
        conn.execute(
            "UPDATE sessions SET revoked_at = now() WHERE token_hash = %s",
            (auth.token_hash,),
        )
    _redis_safe(lambda r: r.delete(f"sess:{auth.token_hash}"))
    log.info("user logged out", extra={"user_id": auth.user_id})


def resolve_session(token: str) -> AuthUser | None:
    """Token -> AuthUser, via Redis cache with PostgreSQL fallback."""
    settings = get_settings()
    token_hash = security.hash_token(token)
    cache_key = f"sess:{token_hash}"

    cached = _redis_safe(lambda r: r.get(cache_key))
    if cached:
        data = json.loads(cached)
        if dt.datetime.fromisoformat(data["expires_at"]) > _now():
            return AuthUser(
                user_id=data["user_id"],
                email=data["email"],
                handle=data["handle"],
                role=data["role"],
                wallet_id=data["wallet_id"],
                token_hash=token_hash,
            )

    with db.transaction() as conn:
        row = db.fetch_one(
            conn,
            """
            SELECT s.expires_at, s.last_used_at,
                   u.id AS user_id, u.email, u.handle, u.role,
                   w.id AS wallet_id
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            JOIN wallets w ON w.user_id = u.id
            WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > now()
            """,
            (token_hash,),
        )
        if row is None:
            return None
        # Sliding expiry: extend at most once per refresh interval so a
        # user who keeps using the app stays signed in indefinitely, but
        # we do not write on every request.
        refresh_after = row["last_used_at"] + dt.timedelta(
            hours=settings.session_refresh_interval_hours
        )
        expires_at = row["expires_at"]
        if _now() >= refresh_after:
            updated = db.fetch_one(
                conn,
                """
                UPDATE sessions
                SET last_used_at = now(),
                    expires_at = now() + make_interval(days => %s)
                WHERE token_hash = %s AND revoked_at IS NULL
                RETURNING expires_at
                """,
                (settings.session_ttl_days, token_hash),
            )
            if updated:
                expires_at = updated["expires_at"]

    auth = AuthUser(
        user_id=str(row["user_id"]),
        email=row["email"],
        handle=row["handle"],
        role=row["role"],
        wallet_id=str(row["wallet_id"]),
        token_hash=token_hash,
    )
    payload = json.dumps(
        {
            "user_id": auth.user_id,
            "email": auth.email,
            "handle": auth.handle,
            "role": auth.role,
            "wallet_id": auth.wallet_id,
            "expires_at": expires_at.isoformat(),
        }
    )
    _redis_safe(lambda r: r.set(cache_key, payload, ex=settings.session_cache_ttl_seconds))
    return auth


def _create_session(conn, user_id: str) -> str:
    settings = get_settings()
    token, token_hash = security.new_session_token()
    conn.execute(
        """
        INSERT INTO sessions (token_hash, user_id, expires_at)
        VALUES (%s, %s, now() + make_interval(days => %s))
        """,
        (token_hash, user_id, settings.session_ttl_days),
    )
    return token


def _check_login_rate_limit(email: str) -> None:
    settings = get_settings()
    key = f"rl:login:{email.lower()}"
    count = _redis_safe(lambda r: r.get(key))
    if count is not None and int(count) >= settings.login_rate_limit_attempts:
        raise RateLimited()


def _record_failed_login(email: str) -> None:
    settings = get_settings()
    key = f"rl:login:{email.lower()}"

    def op(r):
        pipe = r.pipeline()
        pipe.incr(key)
        pipe.expire(key, settings.login_rate_limit_window_seconds)
        pipe.execute()

    _redis_safe(op)


def _redis_safe(fn):
    """Run a Redis operation, degrading gracefully if Redis is down."""
    try:
        return fn(get_redis())
    except Exception:  # noqa: BLE001 - cache failures must never break auth
        log.warning("redis unavailable; falling back to database", exc_info=True)
        return None


def _public_user(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "email": row["email"],
        "handle": row["handle"],
        "role": row["role"],
        "created_at": row["created_at"].isoformat(),
    }


def _public_wallet(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "currency": row["currency"].strip(),
        "balance_cents": row["balance_cents"],
    }


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)
