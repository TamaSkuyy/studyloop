"""Write tools that generate study material: create_quiz, create_flashcards."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.agent.contracts import (
    ToolContext,
    ToolError,
    ToolOutcome,
    ToolSpec,
    evidence_ref_from_chunk,
)
from app.services import study

DEFAULT_QUIZ_QUESTIONS = 5
MAX_QUIZ_QUESTIONS = 10
DEFAULT_FLASHCARDS = 5
MAX_FLASHCARDS = 10
MAX_SOURCE_IDS = 5
MAX_CONCEPT_IDS = 5
FLASHCARD_PREVIEW_LIMIT = 5


class CreateQuizArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, max_length=120)
    source_ids: list[UUID] = Field(default_factory=list, max_length=MAX_SOURCE_IDS)
    concept_ids: list[UUID] = Field(default_factory=list, max_length=MAX_CONCEPT_IDS)
    question_count: int = Field(default=DEFAULT_QUIZ_QUESTIONS, ge=1, le=MAX_QUIZ_QUESTIONS)
    difficulty: Literal["easy", "medium", "hard"] = "medium"


class CreateFlashcardsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_ids: list[UUID] = Field(default_factory=list, max_length=MAX_SOURCE_IDS)
    concept_ids: list[UUID] = Field(default_factory=list, max_length=MAX_CONCEPT_IDS)
    count: int = Field(default=DEFAULT_FLASHCARDS, ge=1, le=MAX_FLASHCARDS)


async def _resolve_evidence(
    ctx: ToolContext, chunk_ids: list[str]
) -> tuple[list[dict[str, Any]], list[Any]]:
    """Resolve generated evidence ids to registry refs (notebook-scoped)."""

    if not chunk_ids:
        return [], []
    refs = await study.get_chunk_refs(ctx.conn, ctx.notebook_id, chunk_ids)
    evidence = [
        evidence_ref_from_chunk(
            chunk_id=row.get("chunk_id"),
            source_id=row.get("source_id"),
            source_title=row.get("source_title"),
            heading=row.get("heading"),
            ordinal=row.get("ordinal"),
            text=row.get("text"),
        )
        for row in refs
    ]
    return list(refs), evidence


def _generation_service() -> Any:
    from app.services import generation

    return generation


async def _create_quiz(ctx: ToolContext, args: CreateQuizArgs) -> ToolOutcome:
    generation = _generation_service()
    generate_quiz = getattr(generation, "generate_quiz", None)
    if not callable(generate_quiz):
        raise ToolError("internal_error", "Quiz generation is not available.")
    saved = await generate_quiz(
        ctx.conn,
        ctx.notebook_id,
        provider=ctx.provider,
        settings=ctx.settings,
        title=args.title or None,
        source_ids=[str(value) for value in args.source_ids] or None,
        concept_ids=[str(value) for value in args.concept_ids] or None,
        question_count=args.question_count,
        difficulty=args.difficulty,
    )
    payload = saved if isinstance(saved, dict) else {}
    quiz = payload.get("quiz") if isinstance(payload.get("quiz"), dict) else payload
    quiz_id_raw = quiz.get("id") or quiz.get("quiz_id")
    if not quiz_id_raw:
        raise ToolError("internal_error", "Quiz generation returned no quiz.")
    quiz_id = str(quiz_id_raw)
    raw_questions = quiz.get("questions") or []
    questions: list[dict[str, Any]] = []
    evidence_ids: list[str] = []
    for index, question in enumerate(raw_questions, start=1):
        if not isinstance(question, dict):
            continue
        question_id = question.get("id") or question.get("question_id")
        if not question_id:
            continue
        chunk_ids = [str(value) for value in (question.get("evidence_chunk_ids") or [])]
        evidence_ids.extend(chunk_ids)
        options = question.get("options") or []
        questions.append(
            {
                "question_id": str(question_id),
                "ordinal": int(question.get("ordinal") or index),
                "kind": question.get("kind") or "short",
                "prompt": question.get("prompt") or "",
                "options": options if isinstance(options, list) else [],
                "evidence_chunk_ids": chunk_ids,
            }
        )
    deduped_evidence_ids = list(dict.fromkeys(evidence_ids))
    _refs, evidence = await _resolve_evidence(ctx, deduped_evidence_ids)
    title = quiz.get("title") or args.title or "Quiz"
    return ToolOutcome(
        result={
            "quiz_id": quiz_id,
            "title": title,
            "question_count": len(questions) or int(quiz.get("question_count") or 0),
            "questions": questions,
        },
        evidence=evidence,
        side_effect={"quiz_id": quiz_id, "question_count": len(questions)},
    )


async def _create_flashcards(ctx: ToolContext, args: CreateFlashcardsArgs) -> ToolOutcome:
    generation = _generation_service()
    generate_flashcards = getattr(generation, "generate_flashcards", None)
    if not callable(generate_flashcards):
        raise ToolError("internal_error", "Flashcard generation is not available.")
    saved = await generate_flashcards(
        ctx.conn,
        ctx.notebook_id,
        provider=ctx.provider,
        settings=ctx.settings,
        source_ids=[str(value) for value in args.source_ids] or None,
        concept_ids=[str(value) for value in args.concept_ids] or None,
        count=args.count,
    )
    payload = saved if isinstance(saved, dict) else {}
    cards = payload.get("flashcards")
    if cards is None and isinstance(payload.get("cards"), list):
        cards = payload.get("cards")
    cards = cards if isinstance(cards, list) else []
    flashcard_ids: list[str] = []
    preview: list[dict[str, Any]] = []
    evidence_ids: list[str] = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        card_id = card.get("id") or card.get("flashcard_id")
        if not card_id:
            continue
        flashcard_ids.append(str(card_id))
        chunk_ids = [str(value) for value in (card.get("evidence_chunk_ids") or [])]
        evidence_ids.extend(chunk_ids)
        if len(preview) < FLASHCARD_PREVIEW_LIMIT:
            preview.append(
                {
                    "front": card.get("front") or "",
                    "back": card.get("back") or "",
                    "evidence_chunk_ids": chunk_ids,
                }
            )
    deduped_evidence_ids = list(dict.fromkeys(evidence_ids))
    _refs, evidence = await _resolve_evidence(ctx, deduped_evidence_ids)
    return ToolOutcome(
        result={
            "flashcard_ids": flashcard_ids,
            "count": len(flashcard_ids),
            "cards_preview": preview,
        },
        evidence=evidence,
        side_effect={"flashcard_ids": flashcard_ids, "card_count": len(flashcard_ids)},
    )


SPECS: list[ToolSpec] = [
    ToolSpec(
        name="create_quiz",
        description=(
            "Generate and save a grounded quiz for this notebook (default 5 questions, "
            "1-10). Optionally scope to source_ids/concept_ids. Returns the quiz id and "
            "questions with their evidence chunk_ids."
        ),
        arguments_model=CreateQuizArgs,
        handler=_create_quiz,
    ),
    ToolSpec(
        name="create_flashcards",
        description=(
            "Generate and save grounded flashcards for this notebook (default 5, 1-10). "
            "Optionally scope to source_ids/concept_ids. Returns flashcard ids and a short "
            "preview with evidence chunk_ids."
        ),
        arguments_model=CreateFlashcardsArgs,
        handler=_create_flashcards,
    ),
]
