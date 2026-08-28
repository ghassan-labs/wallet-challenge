"""Mahfaza API application."""
from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app import db, redis_client
from app.config import get_settings
from app.errors import ApiError, Internal, ValidationApiError
from app.logging_conf import configure_logging, request_id_var
from app.routes import auth, health, support, wallet, webhooks

log = logging.getLogger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate_for_production()
    configure_logging(settings.log_level)
    db.init_pool(
        settings.database_url,
        min_size=settings.db_pool_min,
        max_size=settings.db_pool_max,
    )
    redis_client.init_redis(settings.redis_url)
    log.info("api started", extra={"app_env": settings.app_env})
    yield
    db.close_pool()
    redis_client.close_redis()
    log.info("api stopped")


def create_app() -> FastAPI:
    settings = get_settings()
    docs_enabled = settings.app_env != "production"
    app = FastAPI(
        title="Mahfaza API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception(
                "unhandled error",
                extra={"method": request.method, "path": request.url.path},
            )
            response = JSONResponse(status_code=500, content=Internal().body())
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        if request.url.path not in ("/healthz", "/readyz"):
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
        request_id_var.reset(token)
        return response

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status_code, content=exc.body())

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        details = {
            "errors": [
                {"loc": [str(p) for p in e["loc"]], "message": e["msg"], "type": e["type"]}
                for e in exc.errors()
            ]
        }
        error = ValidationApiError(details=details)
        return JSONResponse(status_code=error.status_code, content=error.body())

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(wallet.router)
    app.include_router(support.router)
    app.include_router(webhooks.router)
    return app


app = create_app()
