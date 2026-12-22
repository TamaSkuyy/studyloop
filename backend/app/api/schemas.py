"""Request bodies accepted by the API.

M1 models are unchanged; M2 adds the study-loop and agent request bodies.
Pydantic models validate shape and coarse limits; route/service code applies
the tighter limits from ``Settings`` (question count, message length) so the
values stay configurable and tests can exercise them with explicit settings.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.constants import MAX_NOTE_CHARS, MAX_REVIEW_ANSWER_CHARS

Difficulty = Literal["easy", "medium", "hard"]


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


class _StudyBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class AgentChatRequest(_StudyBody):
    """Body for ``POST /api/notebooks/{notebook_id}/agent/chat``."""

    message: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None


class QuizCreate(_StudyBody):
    title: str | None = Field(default=None, max_length=120)
    source_ids: list[UUID] = Field(default_factory=list, max_length=5)
    concept_ids: list[UUID] = Field(default_factory=list, max_length=5)
    question_count: int = Field(default=5, ge=1, le=20)
    difficulty: Difficulty = Field(default="medium")


class FlashcardCreate(_StudyBody):
    source_ids: list[UUID] = Field(default_factory=list, max_length=5)
    concept_ids: list[UUID] = Field(default_factory=list, max_length=5)
    count: int = Field(default=5, ge=1, le=20)


class GradeCreate(_StudyBody):
    question_id: UUID
    answer: str = Field(min_length=1, max_length=MAX_REVIEW_ANSWER_CHARS)


class ReviewCreate(_StudyBody):
    """Body for ``POST /api/notebooks/{notebook_id}/flashcards/{id}/review``.

    ``rating`` is the learner's own FSRS rating (1 again .. 4 easy); it is
    never inferred by the server or the agent.
    """

    rating: int = Field(ge=1, le=4)


class NoteCreate(_StudyBody):
    text: str = Field(min_length=1, max_length=MAX_NOTE_CHARS)
    evidence_chunk_ids: list[UUID] = Field(default_factory=list)


__all__ = [
    "AgentChatRequest",
    "ChatRequest",
    "Difficulty",
    "FlashcardCreate",
    "GradeCreate",
    "NotebookCreate",
    "NoteCreate",
    "QuizCreate",
    "ReviewCreate",
    "SourceCreate",
]
