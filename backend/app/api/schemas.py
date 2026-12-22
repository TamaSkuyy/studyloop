"""Request bodies accepted by the M1 API."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NotebookCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)


class SourceCreate(BaseModel):
    kind: Literal["markdown", "text", "url"]
    title: str | None = Field(default=None, max_length=200)
    content: str | None = None
    url: str | None = Field(default=None, max_length=2048)
    origin: str | None = Field(default=None, max_length=2000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None
