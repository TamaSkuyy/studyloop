"""Postgres connection pool and a minimal health check."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


class Database:
    """Thin wrapper around a psycopg async connection pool.

    The pool opens lazily (``min_size=0``) so the API can start and report a
    degraded health state while the database is unreachable, instead of
    crash-looping before it can answer ``/api/health``. Rows come back as dicts.
    """

    def __init__(self, url: str) -> None:
        self._pool = AsyncConnectionPool(
            conninfo=url,
            min_size=0,
            max_size=5,
            timeout=3.0,
            open=False,
            kwargs={"row_factory": dict_row},
        )

    async def open(self) -> None:
        await self._pool.open(wait=True)

    async def close(self) -> None:
        await self._pool.close()

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[AsyncConnection]:
        """Check out a pooled connection for one unit of work."""
        async with self._pool.connection() as conn:
            yield conn

    async def ping(self) -> bool:
        """Return True when a trivial query succeeds; never raise."""
        try:
            async with self._pool.connection() as conn:
                await conn.execute("SELECT 1")
        except Exception:  # noqa: BLE001 - health checks must degrade, not crash
            return False
        return True
