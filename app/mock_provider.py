"""Mock payment provider.

Simulates the async behaviour of a real PSP: after a short delay it calls
the API's payment webhook with an HMAC-SHA256-signed JSON payload, either
confirming or declining the charge. Top-ups of exactly
`MOCK_PROVIDER_DECLINE_AMOUNT_CENTS` (default 666) are declined so the
failure path can be demonstrated.

The signing scheme (`sign`) is shared with the webhook's verification.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import time

import httpx

from app.config import get_settings

log = logging.getLogger("mock_provider")

SIGNATURE_HEADER = "X-Provider-Signature"


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify(body: bytes, secret: str, signature: str) -> bool:
    return hmac.compare_digest(sign(body, secret), signature or "")


def schedule_callback(topup_id: str, amount_cents: int) -> None:
    """Fire-and-forget provider callback after a short delay (mode=auto)."""
    settings = get_settings()
    if settings.mock_provider_mode != "auto":
        return
    thread = threading.Thread(
        target=_deliver,
        args=(topup_id, amount_cents),
        daemon=True,
        name=f"mock-provider-{topup_id[:8]}",
    )
    thread.start()


def _deliver(topup_id: str, amount_cents: int) -> None:
    settings = get_settings()
    time.sleep(settings.mock_provider_delay_seconds)
    status = (
        "failed"
        if amount_cents == settings.mock_provider_decline_amount_cents
        else "succeeded"
    )
    payload = {
        "provider_ref": f"mock-{topup_id}",
        "topup_id": topup_id,
        "status": status,
        "amount_cents": amount_cents,
    }
    body = json.dumps(payload).encode()
    headers = {
        "Content-Type": "application/json",
        SIGNATURE_HEADER: sign(body, settings.payment_provider_secret),
    }
    try:
        response = httpx.post(
            settings.payment_webhook_url, content=body, headers=headers, timeout=10
        )
        log.info(
            "mock provider callback delivered",
            extra={"topup_id": topup_id, "webhook_status": response.status_code},
        )
    except Exception:  # noqa: BLE001 - a real PSP would retry; the mock just logs
        log.warning(
            "mock provider callback failed", extra={"topup_id": topup_id}, exc_info=True
        )
