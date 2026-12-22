"""The grade_answer write tool with the learner-provenance invariant."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.agent.contracts import (
    ToolContext,
    ToolError,
    ToolOutcome,
    ToolSpec,
    answer_is_proven,
    evidence_ref_from_chunk,
)
from app.services import study

MAX_GRADE_ANSWER_CHARS = 2000


class GradeAnswerArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: UUID = Field(description="Id of the quiz question being answered.")
    answer: str = Field(
        min_length=1,
        max_length=MAX_GRADE_ANSWER_CHARS,
        description="The learner's answer, verbatim from their message in this conversation.",
    )


async def _grade_answer(ctx: ToolContext, args: GradeAnswerArgs) -> ToolOutcome:
    if not args.answer.strip():
        raise ToolError("invalid_arguments", "answer must not be blank.")
    # Provenance invariant: only an answer the learner actually wrote in this
    # conversation may be graded; never a synthetic note, tool output, or
    # model-authored rewrite.
    if not answer_is_proven(args.answer, ctx.learner_messages):
        raise ToolError(
            "permission_denied",
            "The answer to grade must be the learner's own answer from this conversation.",
        )
    from app.services import grading

    grade_fn = getattr(grading, "grade_answer", None) or getattr(grading, "grade_question", None)
    if not callable(grade_fn):
        raise ToolError("internal_error", "Grading is not available.")
    result = await grade_fn(
        ctx.conn,
        ctx.notebook_id,
        question_id=args.question_id,
        answer=args.answer,
        provider=ctx.provider,
        settings=ctx.settings,
        source="agent",
        conversation_id=ctx.conversation_id,
    )
    data = result if isinstance(result, dict) else {}
    evidence_ids = [str(value) for value in (data.get("evidence_chunk_ids") or [])]
    evidence = []
    if evidence_ids:
        refs = await study.get_chunk_refs(ctx.conn, ctx.notebook_id, evidence_ids)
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
    attempt_id = data.get("attempt_id")
    if attempt_id is None:
        attempt = data.get("attempt") if isinstance(data.get("attempt"), dict) else {}
        attempt_id = attempt.get("attempt_id") or attempt.get("id")
    question_id = str(data.get("question_id") or args.question_id)
    correct = bool(data.get("correct"))
    try:
        score = float(data.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    feedback = data.get("feedback") or ""
    attempt_id_text = str(attempt_id) if attempt_id is not None else ""
    return ToolOutcome(
        result={
            "attempt_id": attempt_id_text,
            "question_id": question_id,
            "correct": correct,
            "score": score,
            "feedback": feedback,
            "mastery_before": data.get("mastery_before"),
            "mastery_after": data.get("mastery_after"),
            "evidence_chunk_ids": evidence_ids,
        },
        evidence=evidence,
        side_effect={
            "attempt_id": attempt_id_text,
            "question_id": question_id,
            "correct": correct,
            "score": score,
        },
    )


SPECS: list[ToolSpec] = [
    ToolSpec(
        name="grade_answer",
        description=(
            "Grade the learner's answer to one quiz question. The answer must be copied "
            "verbatim from a user message in this conversation; grading records an "
            "attempt and updates mastery from that evidence. Returns attempt id, "
            "correct/score/feedback, mastery before/after, and evidence chunk_ids."
        ),
        arguments_model=GradeAnswerArgs,
        handler=_grade_answer,
    ),
]
