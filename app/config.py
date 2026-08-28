"""Application configuration, 12-factor style: everything comes from the
environment, with development-safe defaults. Production refuses to start
with development secrets (see `validate_for_production`)."""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# Development-only default secrets. Production startup fails if these are
# still in use (see validate_for_production).
_DEV_PAYMENT_SECRET = "dev-payment-provider-secret"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", extra="ignore")

    app_env: Literal["dev", "test", "production"] = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql://mahfaza:mahfaza_dev@localhost:54320/mahfaza"
    db_pool_min: int = 2
    db_pool_max: int = 10

    redis_url: str = "redis://localhost:63790/0"

    # Sessions
    session_ttl_days: int = 30
    # Refresh the sliding expiry at most this often (avoids a DB write on
    # every request from a chatty mobile client).
    session_refresh_interval_hours: int = 24
    session_cache_ttl_seconds: int = 300

    # Login rate limiting (Redis)
    login_rate_limit_attempts: int = 10
    login_rate_limit_window_seconds: int = 900

    # Payments / mock provider
    payment_provider_secret: str = _DEV_PAYMENT_SECRET
    payment_webhook_url: str = "http://localhost:8000/webhooks/payments"
    # "auto": the in-process mock provider calls the webhook shortly after a
    # top-up is created. "manual": nothing is called automatically (used by
    # tests, which fire the webhook themselves).
    mock_provider_mode: Literal["auto", "manual"] = "auto"
    mock_provider_delay_seconds: float = 0.5
    # The mock provider declines top-ups of exactly this amount so the
    # failure path can be exercised end to end.
    mock_provider_decline_amount_cents: int = 666

    def validate_for_production(self) -> None:
        if self.app_env != "production":
            return
        problems = []
        if self.payment_provider_secret == _DEV_PAYMENT_SECRET:
            problems.append("PAYMENT_PROVIDER_SECRET is the development default")
        if "mahfaza_dev" in self.database_url:
            problems.append("DATABASE_URL uses the development password")
        if problems:
            raise RuntimeError(
                "Refusing to start in production with insecure configuration: "
                + "; ".join(problems)
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
