"""Notebook, source ingestion, and grounded chat endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.deps import get_app_settings, get_database, get_provider
from app.api.schemas import ChatRequest, NotebookCreate, SourceCreate
from app.config import Settings
from app.db import Database
from app.providers.base import Provider
from app.services import chat as chat_service
from app.services import ingest
from app.services import notebooks as notebook_service

router = APIRouter(prefix="/api", tags=["notebooks"])

DatabaseDep = Annotated[Database, Depends(get_database)]
ProviderDep = Annotated[Provider, Depends(get_provider)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


@router.get("/notebooks")
async def list_notebooks(db: DatabaseDep) -> dict[str, object]:
    async with db.connection() as conn:
        return {"notebooks": await notebook_service.list_notebooks(conn)}


@router.post("/notebooks", status_code=status.HTTP_201_CREATED)
async def create_notebook(payload: NotebookCreate, db: DatabaseDep) -> dict[str, object]:
    async with db.connection() as conn:
        return await notebook_service.create_notebook(conn, payload.title)


@router.get("/notebooks/{notebook_id}")
async def get_notebook(notebook_id: UUID, db: DatabaseDep) -> dict[str, object]:
    async with db.connection() as conn:
        return await notebook_service.get_notebook(conn, notebook_id)


@router.post("/notebooks/{notebook_id}/sources", status_code=status.HTTP_201_CREATED)
async def add_source(
    notebook_id: UUID,
    payload: SourceCreate,
    db: DatabaseDep,
    provider: ProviderDep,
) -> dict[str, object]:
    async with db.connection() as conn:
        return await ingest.create_source(conn, notebook_id, payload, provider)


@router.post("/notebooks/{notebook_id}/chat")
async def ask(
    notebook_id: UUID,
    payload: ChatRequest,
    db: DatabaseDep,
    provider: ProviderDep,
    settings: SettingsDep,
) -> dict[str, object]:
    async with db.connection() as conn:
        return await chat_service.run_chat(conn, notebook_id, payload, provider, settings)
