"""Persisted conversations with their grounded message history."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import AsyncConnection

from app.errors import NotFoundError
from app.serializers import conversation_dict, message_dict
from app.services.notebooks import as_uuid


async def get_conversation(conn: AsyncConnection, conversation_id: str | UUID) -> dict[str, Any]:
    conversation_uuid = as_uuid(conversation_id)
    cursor = await conn.execute(
        """
        SELECT id, notebook_id, title, created_at, updated_at
        FROM conversations
        WHERE id = %s
        """,
        (conversation_uuid,),
    )
    row = await cursor.fetchone()
    if row is None:
        raise NotFoundError("Conversation not found.")
    cursor = await conn.execute(
        """
        SELECT id, role, content, citations, insufficient_evidence,
               model, prompt_version, latency_ms, usage, kind, agent_run_id,
               created_at
        FROM messages
        WHERE conversation_id = %s
        ORDER BY seq ASC, id ASC
        """,
        (conversation_uuid,),
    )
    messages = [message_dict(message_row) for message_row in await cursor.fetchall()]
    return conversation_dict(row, messages)
