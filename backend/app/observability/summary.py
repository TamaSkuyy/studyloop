"""Aggregate the M3 observability summary from Postgres.

One read-only connection runs the windowed aggregates, today's ledger totals
(UTC day), and the bounded recent lists. Provider-call totals and agent-run
totals are reported separately: agent runs are already recorded in
``agent_runs`` and are never added to the provider ledger.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from psycopg import AsyncConnection

from app.config import Settings
from app.db import Database
from app.observability.limits import as_utc, utc_today_start
from app.providers.base import Provider
from app.serializers import iso
from app.services.study import estimate_cost_usd

RECENT_LIMIT = 10
QUERY_PREVIEW_CHARS = 120
HOURS_MIN = 1
HOURS_MAX = 168

_REQUESTS_SQL = """
SELECT COUNT(*) AS total,
       COUNT(*) FILTER (WHERE status >= 500) AS errors,
       AVG(latency_ms) AS avg_latency_ms
FROM request_events
WHERE created_at >= %s
"""

_PROVIDER_USAGE_SQL = """
SELECT COUNT(*) AS calls,
       COALESCE(SUM(input_tokens), 0) AS input_tokens,
       COALESCE(SUM(output_tokens), 0) AS output_tokens,
       COALESCE(SUM(total_tokens), 0) AS total_tokens,
       COALESCE(SUM(COALESCE(cost_usd, 0)), 0) AS cost_sum
FROM provider_calls
WHERE created_at >= %s
"""

_AGENT_SQL = """
SELECT COUNT(*) AS runs,
       COUNT(*) FILTER (WHERE status = 'completed') AS completed,
       COUNT(*) FILTER (WHERE status = 'refused') AS refused,
       COUNT(*) FILTER (WHERE status = 'budget_exceeded') AS budget_exceeded,
       COUNT(*) FILTER (WHERE status = 'invalid_output') AS invalid_output,
       COUNT(*) FILTER (WHERE status = 'error') AS error,
       COALESCE(SUM(input_tokens), 0) AS input_tokens,
       COALESCE(SUM(output_tokens), 0) AS output_tokens,
       AVG(latency_ms) AS avg_latency_ms
FROM agent_runs
WHERE created_at >= %s
"""

_RETRIEVAL_SQL = """
SELECT COUNT(*) AS runs,
       AVG(latency_ms) AS avg_latency_ms
FROM retrieval_runs
WHERE created_at >= %s
"""

_TODAY_SQL = """
SELECT COUNT(*) AS calls,
       COALESCE(SUM(total_tokens), 0) AS total_tokens,
       COALESCE(SUM(COALESCE(cost_usd, 0)), 0) AS cost_usd
FROM provider_calls
WHERE created_at >= %s
"""

_RECENT_ERRORS_SQL = """
SELECT created_at, route, path, status, error_code, error_message
FROM request_events
WHERE created_at >= %s AND status >= 500
ORDER BY created_at DESC, id DESC
LIMIT %s
"""

_RECENT_RUNS_SQL = """
SELECT r.id, r.notebook_id, n.title AS notebook_title, r.status, r.result_kind,
       r.model, r.latency_ms, r.input_tokens, r.output_tokens, r.created_at
FROM agent_runs r
LEFT JOIN notebooks n ON n.id = r.notebook_id
WHERE r.created_at >= %s
ORDER BY r.created_at DESC, r.id DESC
LIMIT %s
"""

_RECENT_RETRIEVALS_SQL = """
SELECT r.id, r.notebook_id, n.title AS notebook_title, r.conversation_id,
       r.query, r.latency_ms, r.created_at
FROM retrieval_runs r
LEFT JOIN notebooks n ON n.id = r.notebook_id
WHERE r.created_at >= %s
ORDER BY r.created_at DESC, r.id DESC
LIMIT %s
"""


def _int(value: Any) -> int:
    return int(value or 0)


def _avg_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(round(float(value)))


def _preview(text: Any) -> str:
    raw = str(text or "")
    if len(raw) <= QUERY_PREVIEW_CHARS:
        return raw
    return raw[:QUERY_PREVIEW_CHARS]


async def _fetch_row(conn: AsyncConnection, sql: str, params: tuple[Any, ...]) -> Mapping[str, Any]:
    cursor = await conn.execute(sql, params)
    row = await cursor.fetchone()
    return row if isinstance(row, Mapping) else {}


async def _fetch_rows(
    conn: AsyncConnection, sql: str, params: tuple[Any, ...]
) -> list[Mapping[str, Any]]:
    cursor = await conn.execute(sql, params)
    rows = await cursor.fetchall()
    return [row for row in rows if isinstance(row, Mapping)]


def _cost_available(settings: Settings) -> bool:
    return bool(settings.prices_configured)


async def build_summary(
    db: Database,
    settings: Settings,
    hours: int,
    *,
    provider: Provider,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the ``/api/observability/summary`` payload for the clamped window."""
    window_hours = max(HOURS_MIN, min(HOURS_MAX, int(hours)))
    current = as_utc(now)
    since = current - timedelta(hours=window_hours)
    today_start = utc_today_start(current)
    cost_available = _cost_available(settings)

    async with db.connection() as conn:
        requests_row = await _fetch_row(conn, _REQUESTS_SQL, (since,))
        usage_row = await _fetch_row(conn, _PROVIDER_USAGE_SQL, (since,))
        agent_row = await _fetch_row(conn, _AGENT_SQL, (since,))
        retrieval_row = await _fetch_row(conn, _RETRIEVAL_SQL, (since,))
        today_row = await _fetch_row(conn, _TODAY_SQL, (today_start,))
        error_rows = await _fetch_rows(conn, _RECENT_ERRORS_SQL, (since, RECENT_LIMIT))
        run_rows = await _fetch_rows(conn, _RECENT_RUNS_SQL, (since, RECENT_LIMIT))
        retrieval_rows = await _fetch_rows(conn, _RECENT_RETRIEVALS_SQL, (since, RECENT_LIMIT))

    total = _int(requests_row.get("total"))
    errors = _int(requests_row.get("errors"))
    error_rate = round(errors / total, 4) if total else 0.0

    usage_cost = round(float(usage_row.get("cost_sum") or 0.0), 6) if cost_available else None
    agent_input_tokens = _int(agent_row.get("input_tokens"))
    agent_output_tokens = _int(agent_row.get("output_tokens"))
    agent_cost = estimate_cost_usd(
        {"input_tokens": agent_input_tokens, "output_tokens": agent_output_tokens},
        settings,
    )
    today_cost = round(float(today_row.get("cost_usd") or 0.0), 6) if cost_available else None

    recent_errors = [
        {
            "created_at": iso(row.get("created_at")),
            "route": row.get("route") or row.get("path") or "",
            "status": _int(row.get("status")),
            "error_code": row.get("error_code"),
            "message": row.get("error_message"),
        }
        for row in error_rows
    ]

    recent_runs = []
    for row in run_rows:
        input_tokens = _int(row.get("input_tokens"))
        output_tokens = _int(row.get("output_tokens"))
        cost = estimate_cost_usd(
            {"input_tokens": input_tokens, "output_tokens": output_tokens}, settings
        )
        recent_runs.append(
            {
                "id": str(row.get("id")),
                "notebook_id": str(row.get("notebook_id")),
                "notebook_title": row.get("notebook_title"),
                "status": row.get("status"),
                "result_kind": row.get("result_kind"),
                "model": row.get("model") or "",
                "latency_ms": _int(row.get("latency_ms")),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": cost,
                "created_at": iso(row.get("created_at")),
            }
        )

    recent_retrievals = [
        {
            "id": str(row.get("id")),
            "notebook_id": str(row.get("notebook_id")),
            "notebook_title": row.get("notebook_title"),
            "conversation_id": str(row.get("conversation_id")),
            "query_preview": _preview(row.get("query")),
            "latency_ms": _int(row.get("latency_ms")),
            "created_at": iso(row.get("created_at")),
        }
        for row in retrieval_rows
    ]

    return {
        "window_hours": window_hours,
        "generated_at": iso(current),
        "auth": {"enabled": bool(settings.auth_enabled)},
        "provider": {
            "name": provider.name,
            "chat_model": provider.chat_model,
            "embedding_model": provider.embedding_model,
        },
        "requests": {
            "total": total,
            "errors": errors,
            "error_rate": error_rate,
            "avg_latency_ms": _avg_int(requests_row.get("avg_latency_ms")),
        },
        "provider_usage": {
            "calls": _int(usage_row.get("calls")),
            "input_tokens": _int(usage_row.get("input_tokens")),
            "output_tokens": _int(usage_row.get("output_tokens")),
            "total_tokens": _int(usage_row.get("total_tokens")),
            "estimated_cost_usd": usage_cost,
            "cost_available": cost_available,
        },
        "agent": {
            "runs": _int(agent_row.get("runs")),
            "completed": _int(agent_row.get("completed")),
            "refused": _int(agent_row.get("refused")),
            "budget_exceeded": _int(agent_row.get("budget_exceeded")),
            "invalid_output": _int(agent_row.get("invalid_output")),
            "error": _int(agent_row.get("error")),
            "input_tokens": agent_input_tokens,
            "output_tokens": agent_output_tokens,
            "estimated_cost_usd": agent_cost,
            "avg_latency_ms": _avg_int(agent_row.get("avg_latency_ms")),
        },
        "retrieval": {
            "runs": _int(retrieval_row.get("runs")),
            "avg_latency_ms": _avg_int(retrieval_row.get("avg_latency_ms")),
        },
        "today": {
            "provider_calls": _int(today_row.get("calls")),
            "total_tokens": _int(today_row.get("total_tokens")),
            "estimated_cost_usd": today_cost,
            "cost_available": cost_available,
            "limits": {
                "daily_request_limit": int(settings.daily_request_limit),
                "daily_token_limit": int(settings.daily_token_limit),
                "spend_cap_usd": float(settings.spend_cap_usd),
                "rate_limit_requests_per_minute": int(settings.rate_limit_requests_per_minute),
                "rate_limit_heavy_per_minute": int(settings.rate_limit_heavy_per_minute),
            },
        },
        "recent_errors": recent_errors,
        "recent_runs": recent_runs,
        "recent_retrievals": recent_retrievals,
    }
