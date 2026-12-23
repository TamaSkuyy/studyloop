"""Best-effort persistence for ``request_events`` and ``provider_calls``.

Both inserts are deliberately isolated: a failure is logged as a structured
event and never breaks the request or the provider call. Daily budget checks
read the ledger separately and fail closed, so a lost best-effort row cannot
silently bypass a cap.
"""

from __future__ import annotations

import asyncio
from typing import Any

from psycopg import AsyncConnection

from app.config import Settings
from app.db import Database
from app.observability.logging import log_event
from app.observability.redaction import sanitize_exception

_RECORD_TIMEOUT_SECONDS = 1.5
_CONNECT_TIMEOUT_SECONDS = 1.0

_INSERT_REQUEST_EVENT_SQL = """
INSERT INTO request_events (
    request_id, method, path, route, status, latency_ms,
    error_code, error_message, client_ip
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
"""

_INSERT_PROVIDER_CALL_SQL = """
INSERT INTO provider_calls (
    request_id, endpoint, notebook_id, provider, method, model,
    input_tokens, output_tokens, total_tokens, cost_usd,
    latency_ms, status, error_code
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


def _clip(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    return value[:limit]


async def record_request_event(
    db: Database | None,
    settings: Settings,
    *,
    request_id: str,
    method: str,
    path: str,
    route: str,
    status: int,
    latency_ms: int,
    error_code: str | None = None,
    error_message: str | None = None,
    client_ip: str | None = None,
) -> None:
    """Insert one ``request_events`` row; skip when no DB is attached, never raise."""
    if db is None:
        return
    params = (
        request_id,
        method[:16],
        _clip(path, 500),
        _clip(route, 200),
        int(status),
        int(latency_ms),
        _clip(error_code, 100),
        _clip(error_message, 500),
        _clip(client_ip, 100),
    )

    async def _insert() -> None:
        async with db.connection() as conn:
            await conn.execute(_INSERT_REQUEST_EVENT_SQL, params)
            await conn.commit()

    try:
        await asyncio.wait_for(_insert(), timeout=_RECORD_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - observability must never break a request
        log_event(
            "request_event_error",
            level="error",
            request_id=request_id,
            route=route,
            error_type=type(exc).__name__,
            message=sanitize_exception(exc, settings),
        )


async def insert_provider_call(settings: Settings, row: dict[str, Any]) -> None:
    """Insert one ``provider_calls`` row on a short-lived dedicated connection.

    Raises on failure; :class:`app.observability.metering.MeteredProvider` logs
    and swallows so provider calls keep working when the ledger is unavailable.
    """

    async def _insert() -> None:
        conn = await AsyncConnection.connect(
            settings.database_url,
            connect_timeout=_CONNECT_TIMEOUT_SECONDS,
            autocommit=True,
        )
        try:
            await conn.execute(
                _INSERT_PROVIDER_CALL_SQL,
                (
                    row.get("request_id"),
                    row.get("endpoint") or "unknown",
                    row.get("notebook_id"),
                    row.get("provider"),
                    row.get("method"),
                    row.get("model") or "",
                    int(row.get("input_tokens") or 0),
                    int(row.get("output_tokens") or 0),
                    int(row.get("total_tokens") or 0),
                    row.get("cost_usd"),
                    int(row.get("latency_ms") or 0),
                    row.get("status"),
                    row.get("error_code"),
                ),
            )
        finally:
            await conn.close()

    await asyncio.wait_for(_insert(), timeout=_RECORD_TIMEOUT_SECONDS)
