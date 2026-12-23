"""Observability summary route for the M3 trace/cost dashboard.

``GET /api/observability/summary?hours=24`` returns windowed request, provider,
agent, and retrieval aggregates plus today's UTC ledger totals and configured
limits. ``hours`` is clamped to 1..168; non-integer values are rejected by
FastAPI with 422. When ``OBSERVABILITY_ENABLED=false`` the route returns 404.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_app_settings, get_database, get_provider
from app.config import Settings
from app.db import Database
from app.errors import NotFoundError
from app.observability.summary import build_summary
from app.providers.base import Provider

router = APIRouter(prefix="/api/observability", tags=["observability"])

DatabaseDep = Annotated[Database, Depends(get_database)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
ProviderDep = Annotated[Provider, Depends(get_provider)]


@router.get("/summary")
async def observability_summary(
    db: DatabaseDep,
    settings: SettingsDep,
    provider: ProviderDep,
    hours: int = Query(default=24),
) -> dict[str, object]:
    """Return the observability dashboard payload for the requested window."""
    if not settings.observability_enabled:
        raise NotFoundError("Observability is not enabled.")
    return await build_summary(db, settings, hours, provider=provider)
