"""Study-loop endpoints: quizzes, grading, flashcards/reviews, notes, progress.

Thin HTTP layer over ``app.services.study``, ``app.services.generation`` and
``app.services.grading``. Response shapes follow the v2 study-loop contract
(``docs/ARCHITECTURE.md`` §6.1); the quiz/flashcard create routes apply the configured
``quiz_max_questions`` / ``flashcard_max_count`` caps.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_app_settings, get_database, get_provider
from app.api.schemas import (
    FlashcardCreate,
    GradeCreate,
    NoteCreate,
    QuizCreate,
    ReviewCreate,
)
from app.config import Settings
from app.db import Database
from app.errors import InputError
from app.providers.base import Provider
from app.services import generation, grading, study

router = APIRouter(prefix="/api/notebooks/{notebook_id}", tags=["study"])

DatabaseDep = Annotated[Database, Depends(get_database)]
ProviderDep = Annotated[Provider, Depends(get_provider)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


# ---------------------------------------------------------------------------
# Quizzes
# ---------------------------------------------------------------------------


@router.post("/quizzes", status_code=status.HTTP_201_CREATED)
async def create_quiz(
    notebook_id: UUID,
    payload: QuizCreate,
    db: DatabaseDep,
    provider: ProviderDep,
    settings: SettingsDep,
) -> dict[str, object]:
    if payload.question_count > settings.quiz_max_questions:
        raise InputError(f"question_count must be between 1 and {settings.quiz_max_questions}.")
    async with db.connection() as conn:
        return await generation.generate_quiz(
            conn,
            notebook_id,
            provider=provider,
            settings=settings,
            title=payload.title,
            source_ids=payload.source_ids or None,
            concept_ids=payload.concept_ids or None,
            question_count=payload.question_count,
            difficulty=payload.difficulty,
        )


@router.get("/quizzes")
async def list_quizzes(notebook_id: UUID, db: DatabaseDep) -> dict[str, object]:
    async with db.connection() as conn:
        return {"quizzes": await study.list_quizzes(conn, notebook_id)}


@router.get("/quizzes/{quiz_id}")
async def get_quiz(notebook_id: UUID, quiz_id: UUID, db: DatabaseDep) -> dict[str, object]:
    async with db.connection() as conn:
        return await study.get_quiz(conn, notebook_id, quiz_id)


@router.post("/quizzes/{quiz_id}/grade")
async def grade_quiz_answer(
    notebook_id: UUID,
    quiz_id: UUID,
    payload: GradeCreate,
    db: DatabaseDep,
    provider: ProviderDep,
    settings: SettingsDep,
) -> dict[str, object]:
    async with db.connection() as conn:
        # Unwrap the notebook → quiz → question ownership chain first so a
        # question that exists in another quiz/notebook is a 404 and never
        # records an attempt.
        await study.ensure_question_in_quiz(conn, notebook_id, quiz_id, payload.question_id)
        return await grading.grade_answer(
            conn,
            notebook_id,
            question_id=payload.question_id,
            answer=payload.answer,
            provider=provider,
            settings=settings,
            source="learner",
        )


# ---------------------------------------------------------------------------
# Flashcards
# ---------------------------------------------------------------------------


@router.post("/flashcards", status_code=status.HTTP_201_CREATED)
async def create_flashcards(
    notebook_id: UUID,
    payload: FlashcardCreate,
    db: DatabaseDep,
    provider: ProviderDep,
    settings: SettingsDep,
) -> dict[str, object]:
    if payload.count > settings.flashcard_max_count:
        raise InputError(f"count must be between 1 and {settings.flashcard_max_count}.")
    async with db.connection() as conn:
        return await generation.generate_flashcards(
            conn,
            notebook_id,
            provider=provider,
            settings=settings,
            count=payload.count,
            source_ids=payload.source_ids or None,
            concept_ids=payload.concept_ids or None,
        )


@router.get("/flashcards")
async def list_flashcards(
    notebook_id: UUID,
    db: DatabaseDep,
    due: bool = Query(default=False),
) -> dict[str, object]:
    async with db.connection() as conn:
        return await study.list_flashcards(conn, notebook_id, due_only=due)


@router.post("/flashcards/{flashcard_id}/review")
async def review_flashcard(
    notebook_id: UUID,
    flashcard_id: UUID,
    payload: ReviewCreate,
    db: DatabaseDep,
) -> dict[str, object]:
    async with db.connection() as conn:
        return await study.review_flashcard(conn, notebook_id, flashcard_id, payload.rating)


# ---------------------------------------------------------------------------
# Progress, notes, sources
# ---------------------------------------------------------------------------


@router.get("/progress")
async def get_progress(notebook_id: UUID, db: DatabaseDep) -> dict[str, object]:
    async with db.connection() as conn:
        return await study.get_progress(conn, notebook_id)


@router.get("/notes")
async def list_notes(notebook_id: UUID, db: DatabaseDep) -> dict[str, object]:
    async with db.connection() as conn:
        return {"notes": await study.list_notes(conn, notebook_id)}


@router.post("/notes", status_code=status.HTTP_201_CREATED)
async def create_note(
    notebook_id: UUID,
    payload: NoteCreate,
    db: DatabaseDep,
    settings: SettingsDep,
) -> dict[str, object]:
    async with db.connection() as conn:
        return await study.create_note(
            conn,
            notebook_id,
            content=payload.text,
            evidence_chunk_ids=payload.evidence_chunk_ids,
            created_by="learner",
            settings=settings,
        )


@router.get("/sources")
async def list_sources(
    notebook_id: UUID,
    db: DatabaseDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    async with db.connection() as conn:
        return {"sources": await study.list_source_rows(conn, notebook_id, limit=limit)}


@router.get("/sources/{source_id}")
async def get_source(
    notebook_id: UUID,
    source_id: UUID,
    db: DatabaseDep,
    after_ordinal: int = Query(default=0, ge=0),
    limit: int = Query(default=4, ge=1, le=20),
) -> dict[str, object]:
    async with db.connection() as conn:
        return await study.read_source(
            conn, notebook_id, source_id, after_ordinal=after_ordinal, limit=limit
        )
