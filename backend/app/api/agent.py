"""Study-agent HTTP routes: chat, run history, and run traces.

Thin router over the study harness in ``app.agent``.
Imports of the harness are lazy so the rest of the API (and its tests) can
boot even if the agent package is unavailable. Response shapes follow the M2
study-loop contract (``docs/ARCHITECTURE.md`` §6.1):

- ``POST /agent/chat`` → 200 with the §6 chat response (run summary included).
- ``GET /agent/runs`` → ``{"runs": [run summary, ...]}`` newest first.
- ``GET /agent/runs/{run_id}`` → ``{"run": summary + error_message,
  "steps": [...], "tool_calls": [...]}``; 404 when not in the notebook.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_app_settings, get_database, get_provider
from app.api.schemas import AgentChatRequest
from app.config import Settings
from app.db import Database
from app.errors import InputError
from app.providers.base import Provider

router = APIRouter(prefix="/api/notebooks/{notebook_id}/agent", tags=["agent"])

DatabaseDep = Annotated[Database, Depends(get_database)]
ProviderDep = Annotated[Provider, Depends(get_provider)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


@router.post("/chat")
async def agent_chat(
    notebook_id: UUID,
    payload: AgentChatRequest,
    db: DatabaseDep,
    provider: ProviderDep,
    settings: SettingsDep,
) -> dict[str, object]:
    if len(payload.message) > settings.agent_max_message_chars:
        raise InputError(f"Message exceeds the {settings.agent_max_message_chars} character limit.")
    from app.agent.runner import run_agent_chat

    async with db.connection() as conn:
        return await run_agent_chat(
            conn,
            notebook_id,
            message=payload.message,
            conversation_id=payload.conversation_id,
            provider=provider,
            settings=settings,
        )


@router.get("/runs")
async def list_agent_runs(
    notebook_id: UUID,
    db: DatabaseDep,
    settings: SettingsDep,
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, object]:
    from app.agent.trace import list_runs

    async with db.connection() as conn:
        return {"runs": await list_runs(conn, notebook_id, settings, limit=limit)}


@router.get("/runs/{run_id}")
async def get_agent_run(
    notebook_id: UUID,
    run_id: str,
    db: DatabaseDep,
    settings: SettingsDep,
) -> dict[str, object]:
    from app.agent.trace import get_run

    async with db.connection() as conn:
        detail = await get_run(conn, notebook_id, run_id, settings)
    # trace.get_run returns a flat detail (summary + error_message + steps +
    # tool_calls); the HTTP contract nests the run summary under "run" and
    # keeps steps/tool_calls at the top level.
    run = {key: value for key, value in detail.items() if key not in ("steps", "tool_calls")}
    return {
        "run": run,
        "steps": detail.get("steps", []),
        "tool_calls": detail.get("tool_calls", []),
    }
