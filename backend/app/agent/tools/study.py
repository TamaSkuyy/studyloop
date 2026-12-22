"""Read-only study-state tools: get_progress and plan_study_session."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agent.contracts import ToolContext, ToolOutcome, ToolSpec
from app.services import study

PLAN_MIN_MINUTES = 10
PLAN_MAX_MINUTES = 180
DEFAULT_PLAN_MINUTES = 30
PROGRESS_RECENT_ATTEMPTS = 5
PROGRESS_CONCEPTS = 20


class GetProgressArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanStudySessionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minutes: int = Field(
        default=DEFAULT_PLAN_MINUTES,
        ge=PLAN_MIN_MINUTES,
        le=PLAN_MAX_MINUTES,
        description="Total minutes available for the study session (10-180).",
    )


def _progress_payload(progress: dict[str, Any]) -> dict[str, Any]:
    attempts = int(progress.get("quiz_attempts", progress.get("attempt_count", 0)) or 0)
    correct = int(progress.get("correct_attempts", progress.get("correct_count", 0)) or 0)
    accuracy = progress.get("accuracy")
    if accuracy is None:
        accuracy = round(correct / attempts, 4) if attempts else None
    recent: list[dict[str, Any]] = []
    for row in list(progress.get("recent_attempts") or [])[:PROGRESS_RECENT_ATTEMPTS]:
        if not isinstance(row, dict):
            continue
        graded_at = row.get("graded_at") or row.get("created_at")
        recent.append(
            {
                "attempt_id": str(row.get("attempt_id") or ""),
                "quiz_title": row.get("quiz_title") or "",
                "correct": bool(row.get("correct")),
                "score": float(row.get("score") or 0.0),
                "graded_at": str(graded_at) if graded_at is not None else None,
            }
        )
    concepts: list[dict[str, Any]] = []
    for row in list(progress.get("concepts") or [])[:PROGRESS_CONCEPTS]:
        if not isinstance(row, dict):
            continue
        concepts.append(
            {
                "concept_id": str(row.get("concept_id") or ""),
                "name": row.get("name") or "",
                "mastery": float(row.get("mastery") or 0.0),
                "due_cards": int(row.get("due_cards") or 0),
                "attempt_count": int(row.get("attempt_count") or 0),
                "correct_count": int(row.get("correct_count") or 0),
            }
        )
    return {
        "due_cards": int(progress.get("due_cards") or 0),
        "total_cards": int(progress.get("total_cards") or 0),
        "quiz_count": int(progress.get("quizzes_count", progress.get("quiz_count", 0)) or 0),
        "attempt_count": attempts,
        "correct_count": correct,
        "accuracy": accuracy,
        "recent_attempts": recent,
        "concepts": concepts,
    }


def _plan_payload(plan: dict[str, Any], requested_minutes: int) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    for step in plan.get("steps") or []:
        if not isinstance(step, dict):
            continue
        item: dict[str, Any] = {
            "kind": step.get("kind") or "reflection",
            "title": step.get("title") or "",
        }
        if step.get("target_id") is not None:
            item["target_id"] = str(step["target_id"])
        if step.get("count") is not None:
            try:
                item["count"] = int(step["count"])
            except (TypeError, ValueError):
                pass
        try:
            item["minutes"] = int(step.get("minutes") or 0)
        except (TypeError, ValueError):
            item["minutes"] = 0
        item["reason"] = step.get("reason") or ""
        steps.append(item)
    try:
        total_minutes = int(plan.get("minutes") or requested_minutes)
    except (TypeError, ValueError):
        total_minutes = requested_minutes
    return {"minutes": total_minutes, "steps": steps}


async def _get_progress(ctx: ToolContext, _args: GetProgressArgs) -> ToolOutcome:
    progress = await study.get_progress(ctx.conn, ctx.notebook_id)
    return ToolOutcome(result=_progress_payload(progress))


async def _plan_study_session(ctx: ToolContext, args: PlanStudySessionArgs) -> ToolOutcome:
    plan = await study.plan_study_session(ctx.conn, ctx.notebook_id, minutes=args.minutes)
    return ToolOutcome(result=_plan_payload(plan, args.minutes))


SPECS: list[ToolSpec] = [
    ToolSpec(
        name="get_progress",
        description=(
            "Read the notebook's study progress: due cards, quiz/attempt counts, recent "
            "attempts, and per-concept mastery from recorded evidence."
        ),
        arguments_model=GetProgressArgs,
        handler=_get_progress,
    ),
    ToolSpec(
        name="plan_study_session",
        description=(
            "Propose a deterministic, read-only study plan for a number of minutes "
            "(10-180): due-card review, a quiz target, source reading, and reflection. "
            "Writes nothing."
        ),
        arguments_model=PlanStudySessionArgs,
        handler=_plan_study_session,
    ),
]
