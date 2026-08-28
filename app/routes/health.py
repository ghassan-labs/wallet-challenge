"""Liveness and readiness for the load balancer.

- /healthz: process is up (no dependency checks) — liveness.
- /readyz: PostgreSQL and Redis reachable — readiness; returns 503 with
  per-dependency detail when something is down.
"""
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import db
from app.redis_client import get_redis

router = APIRouter(tags=["ops"])


@router.get("/healthz")
def healthz():
    return {"status": "ok"}


@router.get("/readyz")
def readyz():
    checks = {}
    try:
        with db.transaction() as conn:
            conn.execute("SELECT 1")
        checks["postgres"] = "ok"
    except Exception:  # noqa: BLE001
        checks["postgres"] = "unavailable"
    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception:  # noqa: BLE001
        checks["redis"] = "unavailable"

    # Redis is a cache; it degrades but does not block readiness only if
    # you want partial availability. For the beta we require both, so a
    # sick instance is pulled from rotation before users notice.
    ready = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ready" if ready else "not_ready", "checks": checks},
    )
