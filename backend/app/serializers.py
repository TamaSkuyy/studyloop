"""JSON-ready serializers for database rows.

IDs and timestamps are converted explicitly so responses do not depend on
FastAPI's encoder heuristics.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any


def iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def notebook_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "title": row["title"],
        "created_at": iso(row["created_at"]),
        "updated_at": iso(row["updated_at"]),
        "source_count": int(row.get("source_count") or 0),
        "ready_source_count": int(row.get("ready_source_count") or 0),
    }


def source_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "notebook_id": str(row["notebook_id"]),
        "kind": row["kind"],
        "title": row["title"],
        "origin": row.get("origin"),
        "status": row["status"],
        "error": row.get("error"),
        "chunk_count": int(row.get("chunk_count") or 0),
        "created_at": iso(row["created_at"]),
        "updated_at": iso(row["updated_at"]),
    }


def message_dict(row: dict[str, Any]) -> dict[str, Any]:
    citations = row.get("citations")
    usage = row.get("usage")
    agent_run_id = row.get("agent_run_id")
    return {
        "id": str(row["id"]),
        "role": row["role"],
        "content": row["content"],
        "citations": citations if isinstance(citations, list) else [],
        "insufficient_evidence": bool(row.get("insufficient_evidence", False)),
        "created_at": iso(row["created_at"]),
        "model": row.get("model"),
        "prompt_version": row.get("prompt_version"),
        "latency_ms": row.get("latency_ms"),
        "usage": usage if isinstance(usage, dict) else None,
        "kind": row.get("kind"),
        "agent_run_id": str(agent_run_id) if agent_run_id is not None else None,
    }


def conversation_dict(row: dict[str, Any], messages: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "notebook_id": str(row["notebook_id"]),
        "title": row.get("title"),
        "created_at": iso(row["created_at"]),
        "updated_at": iso(row["updated_at"]),
        "messages": messages,
    }
