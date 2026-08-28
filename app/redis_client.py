"""Redis client. Used for session caching and login rate limiting.

Redis is treated as a cache/accelerator, never as the source of truth:
losing it degrades performance (session lookups fall back to PostgreSQL)
but never loses data.
"""
from __future__ import annotations

import redis

_client: redis.Redis | None = None


def init_redis(url: str) -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(url, decode_responses=True)
    return _client


def close_redis() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


def get_redis() -> redis.Redis:
    if _client is None:
        raise RuntimeError("Redis client is not initialised")
    return _client
