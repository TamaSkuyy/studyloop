"""Daily UTC spend/request/token caps checked before heavy provider routes.

The ledger is ``provider_calls``. Checks are fail-closed: if the ledger cannot
be read the request is rejected with 503 rather than risking unbounded spend.
The USD cap only applies when token prices are configured
(``settings.prices_configured``) and ``spend_cap_usd > 0``; the request and
token caps are always enforced. ``SPEND_CAP_USD=0`` disables only the USD cap.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import Settings
from app.db import Database
from app.errors import RateLimitError, UsageLedgerError

RATE_LIMIT_MESSAGE = "Too many requests. Please wait a moment and try again."
LOGIN_RATE_LIMIT_MESSAGE = "Too many login attempts. Please wait a moment and try again."
DAILY_REQUEST_LIMIT_MESSAGE = "The demo daily request limit was reached. Try again after 00:00 UTC."
DAILY_TOKEN_LIMIT_MESSAGE = "The demo daily token limit was reached. Try again after 00:00 UTC."
DAILY_SPEND_LIMIT_MESSAGE = "The demo spend cap was reached. Try again after 00:00 UTC."
LEDGER_UNAVAILABLE_MESSAGE = "The demo usage ledger is unavailable. Try again shortly."

_TODAY_TOTALS_SQL = """
SELECT COUNT(*) AS calls,
       COALESCE(SUM(total_tokens), 0) AS total_tokens,
       COALESCE(SUM(COALESCE(cost_usd, 0)), 0) AS cost_usd
FROM provider_calls
WHERE created_at >= %s
"""


def as_utc(now: datetime | None = None) -> datetime:
    """Return ``now`` (default: current time) as an aware UTC datetime."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        return current.replace(tzinfo=UTC)
    return current.astimezone(UTC)


def utc_today_start(now: datetime | None = None) -> datetime:
    """Midnight UTC at the start of the day containing ``now``."""
    current = as_utc(now)
    return datetime(current.year, current.month, current.day, tzinfo=UTC)


def seconds_until_utc_midnight(now: datetime | None = None) -> int:
    """Whole seconds until the next UTC day boundary, at least 1."""
    current = as_utc(now)
    next_midnight = utc_today_start(current) + timedelta(days=1)
    return max(1, int((next_midnight - current).total_seconds()))


def _today_totals(row: Any) -> tuple[int, int, float]:
    if isinstance(row, Mapping):
        return (
            int(row.get("calls") or 0),
            int(row.get("total_tokens") or 0),
            float(row.get("cost_usd") or 0.0),
        )
    calls, total_tokens, cost_usd = row
    return int(calls or 0), int(total_tokens or 0), float(cost_usd or 0.0)


async def check_daily_caps(
    db: Database | None,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> None:
    """Raise 429 when today's provider usage is at or above a configured cap.

    Raises :class:`UsageLedgerError` (503) when the ledger cannot be read.
    """
    current = as_utc(now)
    today_start = utc_today_start(current)
    if db is None:
        raise UsageLedgerError(LEDGER_UNAVAILABLE_MESSAGE)
    try:
        async with db.connection() as conn:
            cursor = await conn.execute(_TODAY_TOTALS_SQL, (today_start,))
            row = await cursor.fetchone()
    except Exception as exc:  # noqa: BLE001 - fail closed on any ledger read failure
        raise UsageLedgerError(LEDGER_UNAVAILABLE_MESSAGE) from exc
    if row is None:
        raise UsageLedgerError(LEDGER_UNAVAILABLE_MESSAGE)

    calls, total_tokens, cost_usd = _today_totals(row)
    retry_after = str(seconds_until_utc_midnight(current))
    headers = {"Retry-After": retry_after}
    if calls >= settings.daily_request_limit:
        raise RateLimitError(DAILY_REQUEST_LIMIT_MESSAGE, headers=headers)
    if total_tokens >= settings.daily_token_limit:
        raise RateLimitError(DAILY_TOKEN_LIMIT_MESSAGE, headers=headers)
    if (
        settings.prices_configured
        and settings.spend_cap_usd > 0
        and cost_usd >= settings.spend_cap_usd
    ):
        raise RateLimitError(DAILY_SPEND_LIMIT_MESSAGE, headers=headers)
