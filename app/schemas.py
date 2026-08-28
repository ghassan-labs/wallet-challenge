"""Request schemas. All write-endpoint bodies use extra="forbid" so unknown
fields are rejected (VALIDATION_ERROR) instead of silently ignored."""
from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# Per-operation cap; keeps amounts far away from bigint limits and catches
# fat-fingered client bugs. Documented in the README.
MAX_AMOUNT_CENTS = 100_000_000  # $1,000,000
MIN_AMOUNT_CENTS = 100  # $1


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterRequest(StrictModel):
    email: EmailStr
    handle: str = Field(min_length=3, max_length=30, pattern=r"^[A-Za-z0-9_]+$")
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(StrictModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


# Amount minimum (1 USD) is a business rule enforced in the services with
# the dedicated AMOUNT_TOO_SMALL error code; schemas only require a
# positive integer within the cap.
class TopupRequest(StrictModel):
    amount_cents: int = Field(ge=1, le=MAX_AMOUNT_CENTS)


class TransferRequest(StrictModel):
    recipient_handle: str = Field(min_length=3, max_length=30, pattern=r"^[A-Za-z0-9_]+$")
    amount_cents: int = Field(ge=1, le=MAX_AMOUNT_CENTS)


class WebhookPayload(StrictModel):
    provider_ref: str = Field(min_length=1, max_length=100)
    topup_id: UUID
    status: str = Field(pattern=r"^(succeeded|failed)$")
    amount_cents: int = Field(ge=1, le=MAX_AMOUNT_CENTS)
