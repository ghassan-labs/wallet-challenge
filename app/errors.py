"""Structured API errors.

Every error response has the shape:

    {"error": {"code": "<MACHINE_READABLE_CODE>", "message": "...", "details": {...}}}

Codes are stable and machine readable; messages are for humans and may
change. Stack traces are never sent to clients.
"""
from __future__ import annotations

from typing import Any


class ApiError(Exception):
    status_code = 400
    code = "BAD_REQUEST"

    def __init__(self, message: str | None = None, *, details: dict[str, Any] | None = None):
        self.message = message or self.default_message
        self.details = details
        super().__init__(self.message)

    default_message = "Bad request."

    def body(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            error["details"] = self.details
        return {"error": error}


class ValidationApiError(ApiError):
    status_code = 422
    code = "VALIDATION_ERROR"
    default_message = "Request validation failed."


class Unauthenticated(ApiError):
    status_code = 401
    code = "UNAUTHENTICATED"
    default_message = "Authentication required."


class InvalidCredentials(ApiError):
    status_code = 401
    code = "INVALID_CREDENTIALS"
    default_message = "Invalid email or password."


class InvalidSignature(ApiError):
    status_code = 401
    code = "INVALID_SIGNATURE"
    default_message = "Invalid webhook signature."


class Forbidden(ApiError):
    status_code = 403
    code = "FORBIDDEN"
    default_message = "You do not have access to this resource."


class NotFound(ApiError):
    status_code = 404
    code = "NOT_FOUND"
    default_message = "Resource not found."


class EmailTaken(ApiError):
    status_code = 409
    code = "EMAIL_TAKEN"
    default_message = "An account with this email already exists."


class HandleTaken(ApiError):
    status_code = 409
    code = "HANDLE_TAKEN"
    default_message = "This handle is already taken."


class RecipientNotFound(ApiError):
    status_code = 404
    code = "RECIPIENT_NOT_FOUND"
    default_message = "No user with that handle."


class SelfTransfer(ApiError):
    status_code = 422
    code = "SELF_TRANSFER"
    default_message = "You cannot transfer money to yourself."


class AmountTooSmall(ApiError):
    status_code = 422
    code = "AMOUNT_TOO_SMALL"
    default_message = "Minimum amount is 1 USD (100 cents)."


class InsufficientFunds(ApiError):
    status_code = 422
    code = "INSUFFICIENT_FUNDS"
    default_message = "Wallet balance is too low for this transfer."


class IdempotencyKeyRequired(ApiError):
    status_code = 400
    code = "IDEMPOTENCY_KEY_REQUIRED"
    default_message = "This endpoint requires an Idempotency-Key header."


class IdempotencyKeyConflict(ApiError):
    status_code = 409
    code = "IDEMPOTENCY_KEY_CONFLICT"
    default_message = "This Idempotency-Key was already used with a different request."


class RateLimited(ApiError):
    status_code = 429
    code = "RATE_LIMITED"
    default_message = "Too many attempts. Try again later."


class NotReady(ApiError):
    status_code = 503
    code = "NOT_READY"
    default_message = "Service dependencies are not ready."


class Internal(ApiError):
    status_code = 500
    code = "INTERNAL"
    default_message = "Internal server error."
