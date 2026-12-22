"""Conversation history endpoint."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.deps import get_database
from app.db import Database
from app.services import conversations as conversation_service

router = APIRouter(prefix="/api/conversations", tags=["conversations"])

DatabaseDep = Annotated[Database, Depends(get_database)]


@router.get("/{conversation_id}")
async def get_conversation(conversation_id: UUID, db: DatabaseDep) -> dict[str, object]:
    async with db.connection() as conn:
        return await conversation_service.get_conversation(conn, conversation_id)
