"""Quiz answer grading: deterministic MCQ/ exact-match plus model-judged short answers.

Rules (v2 study-loop spec):

- MCQ: deterministic selection from option index ``0..3``, letter ``A..D``
  (case-insensitive), or exact option text. Feedback names the correct option
  text. ``graded_by="mcq"``, score 1.0/0.0.
- Short answer: normalized exact match to the reference answer gives
  ``graded_by="exact"``, score 1.0, feedback "Matches the reference answer.".
  Otherwise one model call with the ``m2-grade-v1`` prompt; ``graded_by="model"``
  even with the demo provider. The returned score must be 0..1 and
  ``correct`` must equal ``score >= 0.6``; invalid output is retried once and
  then raises ``ProviderFailure`` (502).
- Attempts record learner-supplied answers only (never invented by the agent).
  Mastery updates only from recorded attempts: ``attempt_count += 1``,
  ``correct_count += correct``, ``mastery = correct_count / attempt_count``
  (rounded to 4 decimals), applied atomically with the attempt insert.
- ``mastery_before``/``mastery_after`` are ``None`` when the question has no
  concept.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.config import Settings
from app.constants import MAX_REVIEW_ANSWER_CHARS
from app.errors import (
    InputError,
    InvalidStudyOutput,
    NotFoundError,
    ProviderFailure,
)
from app.providers.base import ChatMessage, Provider, ProviderError
from app.rag.study_prompts import EvidenceItem, build_grade_messages
from app.serializers import iso
from app.services.generation import merge_usage, parse_json_object
from app.services.notebooks import as_uuid, ensure_notebook
from app.services.study import get_chunk_refs

__all__ = ["grade_answer", "normalize_answer", "parse_grade_response", "select_mcq_option"]

CORRECT_SCORE_THRESHOLD = 0.6
EXACT_MATCH_FEEDBACK = "Matches the reference answer."
NO_GRADE_MESSAGE = "The model did not return a valid grade."
_TRAILING_PUNCTUATION = ".!?;:"
_QUOTE_PAIRS = (('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"), ("`", "`"))


def _utc_now() -> datetime:
    return datetime.now(UTC)


def parse_grade_response(content: str | None) -> dict[str, Any] | None:
    """Parse and validate a model grading response, or return ``None``.

    Requires one JSON object with: ``correct`` (bool), ``score`` (number in
    0..1), ``correct`` equal to ``score >= 0.6``, and non-empty ``feedback``.
    Returns ``{"correct": bool, "score": float, "feedback": str}``.
    """
    payload = parse_json_object(content)
    if payload is None:
        return None
    try:
        return _validate_grade_payload(payload)
    except InvalidStudyOutput:
        return None


def _validate_grade_payload(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise InvalidStudyOutput(NO_GRADE_MESSAGE)
    correct = payload.get("correct")
    score = payload.get("score")
    feedback = payload.get("feedback")
    if not isinstance(correct, bool):
        raise InvalidStudyOutput(NO_GRADE_MESSAGE)
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        raise InvalidStudyOutput(NO_GRADE_MESSAGE)
    score_value = float(score)
    if not 0.0 <= score_value <= 1.0:
        raise InvalidStudyOutput(NO_GRADE_MESSAGE)
    if correct != (score_value >= CORRECT_SCORE_THRESHOLD):
        raise InvalidStudyOutput(NO_GRADE_MESSAGE)
    if not isinstance(feedback, str) or not feedback.strip():
        raise InvalidStudyOutput(NO_GRADE_MESSAGE)
    return {"correct": correct, "score": score_value, "feedback": feedback.strip()}


def normalize_answer(value: str) -> str:
    """Normalize an answer for exact comparison.

    Case-folds, collapses whitespace, strips surrounding quotation marks and
    trailing sentence punctuation. Used only for the short-answer exact match;
    the stored/displayed answer always stays as the learner supplied it
    (trimmed).
    """
    text = " ".join(value.casefold().split())
    changed = True
    while changed and text:
        changed = False
        for left, right in _QUOTE_PAIRS:
            if len(text) >= 2 and text.startswith(left) and text.endswith(right):
                text = text[len(left) : len(text) - len(right)].strip()
                changed = True
        while text and text[-1] in _TRAILING_PUNCTUATION:
            text = text[:-1].rstrip()
            changed = True
    return text


def select_mcq_option(answer: str, options: Sequence[str]) -> int | None:
    """Resolve an MCQ answer to a 0-based option index, or ``None`` if unmatched.

    Accepts an option index (``"0"``..``"3"``), a letter (``"A"``..``"D"``,
    case-insensitive), or the exact option text (trimmed).
    """
    text = answer.strip()
    if not text:
        return None
    if len(text) == 1 and text.isdigit():
        index = int(text)
        return index if 0 <= index < len(options) else None
    if len(text) == 1 and text.isalpha():
        index = ord(text.upper()) - ord("A")
        return index if 0 <= index < len(options) else None
    for index, option in enumerate(options):
        if text == str(option).strip():
            return index
    return None


async def _chat_once(provider: Provider, messages: Sequence[ChatMessage]) -> Any:
    try:
        return await provider.chat(messages)
    except ProviderError as exc:
        raise ProviderFailure(str(exc)) from exc


async def _judge_short_answer(
    provider: Provider,
    messages: Sequence[ChatMessage],
) -> tuple[dict[str, Any], dict[str, int], str]:
    """Call the model judge, retrying once on malformed/invalid output."""
    usages: list[dict[str, int]] = []
    model = ""
    for _attempt in range(2):
        result = await _chat_once(provider, messages)
        usages.append(getattr(result, "usage", {}) or {})
        model = str(getattr(result, "model", "") or provider.chat_model)
        payload = parse_json_object(result.content)
        try:
            grade = _validate_grade_payload(payload)
        except InvalidStudyOutput:
            continue
        return grade, merge_usage(*usages), model
    raise ProviderFailure(NO_GRADE_MESSAGE)


def _mcq_result(
    answer: str,
    options: Sequence[str],
    correct_index: int,
) -> tuple[bool, float, str, str]:
    """Return ``(correct, score, feedback, correct_option_text)`` for an MCQ."""
    correct_text = str(options[correct_index]) if 0 <= correct_index < len(options) else ""
    selected = select_mcq_option(answer, options)
    correct = selected is not None and selected == correct_index
    if correct:
        feedback = f"Correct. The answer is {correct_text}." if correct_text else "Correct."
    else:
        feedback = (
            f"Incorrect. The correct answer is {correct_text}." if correct_text else "Incorrect."
        )
    return correct, (1.0 if correct else 0.0), feedback, correct_text


async def grade_answer(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    *,
    question_id: str | UUID,
    answer: str,
    provider: Provider,
    settings: Settings,
    source: str = "learner",
    conversation_id: str | UUID | None = None,
) -> dict[str, Any]:
    """Grade one learner answer against a stored quiz question.

    Returns the flat §5 grading result (attempt id, correctness/score/feedback,
    graded_by, source, evidence ids, concept id, mastery before/after, correct
    option/reference answer, explanation, model, usage, created_at). Cross-
    notebook or unknown question ids raise ``NotFoundError`` with no writes.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    if source not in ("learner", "agent"):
        raise InputError("Grading source must be 'learner' or 'agent'.")
    if not isinstance(answer, str):
        raise InputError("Answer must be a string.")
    cleaned_answer = answer.strip()
    if not cleaned_answer:
        raise InputError("Answer must not be empty.")
    if len(cleaned_answer) > MAX_REVIEW_ANSWER_CHARS:
        raise InputError(f"Answer exceeds the {MAX_REVIEW_ANSWER_CHARS} character limit.")
    try:
        question_uuid = as_uuid(question_id)
    except (ValueError, AttributeError, TypeError) as exc:
        raise NotFoundError("Question not found.") from exc
    cursor = await conn.execute(
        """
        SELECT id, quiz_id, notebook_id, concept_id, kind, prompt, options,
               correct_option, reference_answer, explanation, evidence_chunk_ids
        FROM quiz_questions
        WHERE id = %s AND notebook_id = %s
        """,
        (question_uuid, notebook_uuid),
    )
    question = await cursor.fetchone()
    if question is None:
        raise NotFoundError("Question not found.")

    conversation_uuid: UUID | None = None
    if conversation_id is not None:
        try:
            conversation_uuid = as_uuid(conversation_id)
        except (ValueError, AttributeError, TypeError) as exc:
            raise InputError("Conversation id is invalid.") from exc
        cursor = await conn.execute(
            "SELECT id FROM conversations WHERE id = %s AND notebook_id = %s",
            (conversation_uuid, notebook_uuid),
        )
        if await cursor.fetchone() is None:
            raise NotFoundError("Conversation not found.")

    stored_evidence = question["evidence_chunk_ids"]
    stored_ids = (
        [str(item) for item in stored_evidence] if isinstance(stored_evidence, list) else []
    )
    refs = await get_chunk_refs(conn, notebook_uuid, stored_ids)
    evidence_ids = [ref["chunk_id"] for ref in refs] or stored_ids
    explanation = question["explanation"] or ""
    reference_answer = question["reference_answer"]
    correct_option: int | None = None
    correct_option_text: str | None = None
    model = ""
    usage: dict[str, int] = {}

    if question["kind"] == "mcq":
        options_raw = question["options"]
        options = [str(item) for item in options_raw] if isinstance(options_raw, list) else []
        index = question["correct_option"]
        if not isinstance(index, int) or isinstance(index, bool):
            raise ProviderFailure(NO_GRADE_MESSAGE)
        correct_option = index
        correct, score, feedback, correct_option_text = _mcq_result(cleaned_answer, options, index)
        graded_by = "mcq"
    else:
        reference = str(reference_answer or "")
        normalized_answer = normalize_answer(cleaned_answer)
        normalized_reference = normalize_answer(reference)
        if normalized_answer and normalized_answer == normalized_reference:
            correct = True
            score = 1.0
            feedback = EXACT_MATCH_FEEDBACK
            graded_by = "exact"
        else:
            evidence = [
                EvidenceItem(
                    chunk_id=ref["chunk_id"],
                    source_title=ref["source_title"],
                    heading=ref["heading"],
                    text=ref["text"],
                )
                for ref in refs
            ]
            messages = build_grade_messages(
                question=question["prompt"],
                reference_answer=reference,
                learner_answer=cleaned_answer,
                evidence=evidence,
            )
            grade, usage, model = await _judge_short_answer(provider, messages)
            correct = bool(grade["correct"])
            score = float(grade["score"])
            feedback = str(grade["feedback"])
            graded_by = "model"

    created_at = _utc_now()
    concept_uuid: UUID | None = question["concept_id"]
    mastery_before: float | None = None
    mastery_after: float | None = None
    async with conn.transaction():
        if concept_uuid is not None:
            await conn.execute(
                """
                INSERT INTO concept_mastery (concept_id, notebook_id)
                VALUES (%s, %s)
                ON CONFLICT (concept_id) DO NOTHING
                """,
                (concept_uuid, notebook_uuid),
            )
            cursor = await conn.execute(
                """
                SELECT mastery, attempt_count, correct_count
                FROM concept_mastery
                WHERE concept_id = %s
                FOR UPDATE
                """,
                (concept_uuid,),
            )
            mastery_row = await cursor.fetchone()
            assert mastery_row is not None
            mastery_before = float(mastery_row["mastery"])
            attempt_count = int(mastery_row["attempt_count"]) + 1
            correct_count = int(mastery_row["correct_count"]) + (1 if correct else 0)
            mastery_after = round(correct_count / attempt_count, 4)
            await conn.execute(
                """
                UPDATE concept_mastery
                SET mastery = %s, attempt_count = %s, correct_count = %s,
                    last_attempt_at = %s, updated_at = %s
                WHERE concept_id = %s
                """,
                (
                    mastery_after,
                    attempt_count,
                    correct_count,
                    created_at,
                    created_at,
                    concept_uuid,
                ),
            )
        cursor = await conn.execute(
            """
            INSERT INTO attempts (
                notebook_id, question_id, concept_id, user_answer, correct, score,
                feedback, evidence_chunk_ids, graded_by, source, conversation_id,
                model, usage, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, created_at
            """,
            (
                notebook_uuid,
                question_uuid,
                concept_uuid,
                cleaned_answer,
                correct,
                score,
                feedback,
                Jsonb(evidence_ids),
                graded_by,
                source,
                conversation_uuid,
                model,
                Jsonb(usage),
                created_at,
            ),
        )
        attempt_row = await cursor.fetchone()
    assert attempt_row is not None
    return {
        "attempt_id": str(attempt_row["id"]),
        "question_id": str(question_uuid),
        "user_answer": cleaned_answer,
        "correct": bool(correct),
        "score": float(score),
        "feedback": feedback,
        "graded_by": graded_by,
        "source": source,
        "evidence_chunk_ids": evidence_ids,
        "concept_id": str(concept_uuid) if concept_uuid is not None else None,
        "mastery_before": mastery_before,
        "mastery_after": mastery_after,
        "correct_option": correct_option,
        "correct_option_text": correct_option_text,
        "reference_answer": (str(reference_answer) if reference_answer is not None else None),
        "explanation": explanation,
        "model": model,
        "usage": usage,
        "created_at": iso(attempt_row["created_at"]),
    }
