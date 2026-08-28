"""PostgreSQL access via a psycopg3 connection pool.

All money-moving code paths run inside explicit transactions obtained from
`transaction()`. Rows are returned as dicts.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool: ConnectionPool | None = None


def init_pool(conninfo: str, min_size: int = 2, max_size: int = 10) -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            conninfo,
            min_size=min_size,
            max_size=max_size,
            kwargs={"row_factory": dict_row},
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def get_pool() -> ConnectionPool:
    if _pool is None:
        raise RuntimeError("Database pool is not initialised")
    return _pool


@contextmanager
def transaction(isolation: str | None = None) -> Iterator[psycopg.Connection]:
    """A pooled connection wrapped in a transaction.

    Commits on success, rolls back on any exception. `isolation` may be
    e.g. "REPEATABLE READ" for consistent multi-statement reads.
    """
    with get_pool().connection() as conn:
        with conn.transaction():
            if isolation:
                conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            yield conn


def fetch_one(conn: psycopg.Connection, query: str, params: Any = None) -> dict | None:
    return conn.execute(query, params).fetchone()


def fetch_all(conn: psycopg.Connection, query: str, params: Any = None) -> list[dict]:
    return conn.execute(query, params).fetchall()
