"""Inbound payment-provider webhook.

The raw body is HMAC-verified against PAYMENT_PROVIDER_SECRET before any
parsing; unsigned or tampered payloads are rejected."""
import json
import logging

from fastapi import APIRouter, Request
from pydantic import ValidationError

from app import mock_provider
from app.config import get_settings
from app.errors import InvalidSignature, ValidationApiError
from app.schemas import WebhookPayload
from app.services import topups

log = logging.getLogger("webhooks")

router = APIRouter(tags=["webhooks"])


@router.post("/webhooks/payments")
async def payment_webhook(request: Request):
    body = await request.body()
    signature = request.headers.get(mock_provider.SIGNATURE_HEADER, "")
    if not mock_provider.verify(body, get_settings().payment_provider_secret, signature):
        log.warning("webhook rejected: bad signature")
        raise InvalidSignature()
    try:
        payload = WebhookPayload(**json.loads(body))
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValidationApiError("Webhook body is not valid JSON.") from exc
    except ValidationError as exc:
        raise ValidationApiError(
            "Webhook payload failed validation.",
            details={"errors": exc.errors(include_url=False, include_input=False)},
        ) from exc
    return topups.process_webhook(payload)
