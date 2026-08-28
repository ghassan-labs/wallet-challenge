"""FastAPI dependencies for authentication and authorization."""
from __future__ import annotations

from fastapi import Depends, Header

from app.errors import Forbidden, Unauthenticated
from app.services import accounts
from app.services.accounts import AuthUser


def current_user(authorization: str | None = Header(default=None)) -> AuthUser:
    if not authorization or not authorization.startswith("Bearer "):
        raise Unauthenticated()
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise Unauthenticated()
    auth = accounts.resolve_session(token)
    if auth is None:
        raise Unauthenticated("Session is invalid or expired.")
    return auth


def support_user(auth: AuthUser = Depends(current_user)) -> AuthUser:
    if auth.role != "support":
        raise Forbidden("Support role required.")
    return auth
