"""Quiz and flashcard generation from notebook evidence.

Generation is a grounded-only path:

1. Select ready-source evidence deterministically from the notebook (optionally
   restricted to requested source ids), ordered by source creation time and
   chunk ordinal, spread round-robin across sources, capped at
   ``MAX_EVIDENCE_CHUNKS`` chunks of ``EVIDENCE_CHAR_LIMIT`` characters.
2. Ask the provider for one JSON object (quiz or flashcards).
3. Validate every item strictly: citation ids must come from the exact
   evidence set sent to the model; MCQ options must be 4 distinct options with
   a 0-based index; short questions need a reference answer and explanation.
4. Retry once on malformed/invalid output; if the retry still yields no valid
   item, raise ``ProviderFailure`` (502) and persist nothing.
5. Persist quiz/questions or flashcards (with initial FSRS state, due now) in
   one transaction, attached to get-or-created concepts.

``get_chunk_refs`` is re-exported here per the study-loop spec so callers may
import it from either module.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.config import Settings
from app.constants import QUIZ_DIFFICULTIES
from app.errors import (
    InputError,
    NoSourcesError,
    NotFoundError,
    ProviderFailure,
)
from app.providers.base import ChatMessage, Provider, ProviderError
from app.rag.study_prompts import (
    EVIDENCE_CHAR_LIMIT,
    FLASHCARD_PROMPT_VERSION,
    MAX_EVIDENCE_CHUNKS,
    QUIZ_PROMPT_VERSION,
    EvidenceItem,
    build_flashcard_messages,
    build_quiz_messages,
)
from app.services.notebooks import as_uuid, ensure_notebook
from app.services.study import (
    card_dict,
    ensure_concept,
    get_chunk_refs,
    get_quiz,
    normalize_concept_name,
)

__all__ = [
    "generate_flashcards",
    "generate_quiz",
    "get_chunk_refs",
    "merge_usage",
    "parse_flashcard_response",
    "parse_json_object",
    "parse_quiz_response",
]

MAX_FILTER_IDS = 5
MAX_QUESTION_COUNT = 20
MAX_FLASHCARD_COUNT = 20
MAX_QUIZ_TITLE_CHARS = 120
NO_SOURCES_MESSAGE = "Add a ready source before generating study material."
NO_QUIZ_MESSAGE = "The model did not return valid quiz questions."
NO_FLASHCARD_MESSAGE = "The model did not return valid flashcards."

_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


def _utc_now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# Parsing helpers (pure; unit-testable without a database)


def parse_json_object(content: str | None) -> dict[str, Any] | None:
    """Parse one JSON object strictly, tolerating a single Markdown fence."""
    if not isinstance(content, str):
        return None
    text = content.strip()
    if not text:
        return None
    fenced = _FENCE_RE.match(text)
    if fenced is not None:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _clean_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _evidence_id_list(evidence_refs: Sequence[str | UUID | Mapping[str, Any]]) -> list[str]:
    """Extract ordered chunk ids from evidence refs (or raw ids)."""
    result: list[str] = []
    seen: set[str] = set()
    for ref in evidence_refs or ():
        raw: object
        if isinstance(ref, Mapping):
            raw = ref.get("chunk_id")
        else:
            raw = ref
        try:
            value = str(raw if isinstance(raw, UUID) else UUID(str(raw)))
        except (ValueError, AttributeError, TypeError):
            continue
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _validated_citations(raw: object, evidence_ids: Sequence[str]) -> list[str] | None:
    """Keep cited ids that are in the evidence set sent to the model.

    Returns ``None`` when the field is not a list or no cited id resolves;
    callers reject such items so nothing ungrounded is ever persisted.
    """
    if not isinstance(raw, list):
        return None
    allowed = set(evidence_ids)
    result: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, (str, UUID)):
            continue
        value = str(entry).strip()
        if value in allowed and value not in seen:
            seen.add(value)
            result.append(value)
    return result or None


def _validate_quiz_item(raw: object, evidence_ids: Sequence[str]) -> dict[str, Any] | None:
    """Validate one raw quiz item; return normalized item or ``None`` to reject."""
    if not isinstance(raw, Mapping):
        return None
    kind = raw.get("kind")
    if kind not in ("mcq", "short"):
        return None
    prompt = _clean_text(raw.get("prompt"))
    explanation = _clean_text(raw.get("explanation"))
    citations = _validated_citations(raw.get("evidence_chunk_ids"), evidence_ids)
    if prompt is None or explanation is None or citations is None:
        return None
    concept = normalize_concept_name(raw.get("concept"))
    if kind == "mcq":
        raw_options = raw.get("options")
        if not isinstance(raw_options, list) or len(raw_options) != 4:
            return None
        options: list[str] = []
        for option in raw_options:
            cleaned = _clean_text(option)
            if cleaned is None:
                return None
            options.append(cleaned)
        if len(set(options)) != 4:
            return None
        answer_index = raw.get("answer_index")
        if (
            isinstance(answer_index, bool)
            or not isinstance(answer_index, int)
            or not 0 <= answer_index <= 3
        ):
            return None
        return {
            "kind": "mcq",
            "prompt": prompt,
            "options": options,
            "correct_option": answer_index,
            "reference_answer": None,
            "explanation": explanation,
            "concept": concept,
            "evidence_chunk_ids": citations,
        }
    reference_answer = _clean_text(raw.get("reference_answer"))
    if reference_answer is None:
        return None
    return {
        "kind": "short",
        "prompt": prompt,
        "options": [],
        "correct_option": None,
        "reference_answer": reference_answer,
        "explanation": explanation,
        "concept": concept,
        "evidence_chunk_ids": citations,
    }


def parse_quiz_response(
    content: str | None,
    evidence_refs: Sequence[str | UUID | Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Parse and validate a quiz generation response.

    Returns ``None`` when the payload is not a JSON object with a ``questions``
    list (malformed output; callers retry). Otherwise returns
    ``{"title": str | None, "questions": [validated items], "rejected": int}``
    where items citing evidence outside ``evidence_refs`` (or otherwise
    invalid) are dropped and counted in ``rejected``. A result with zero
    questions means "no valid items" and is also retried by callers.
    """
    payload = parse_json_object(content)
    if payload is None:
        return None
    raw_questions = payload.get("questions")
    if not isinstance(raw_questions, list):
        return None
    title = _clean_text(payload.get("title"))
    if title is not None:
        title = title[:MAX_QUIZ_TITLE_CHARS].strip() or None
    evidence_ids = _evidence_id_list(evidence_refs)
    items: list[dict[str, Any]] = []
    for raw in raw_questions:
        item = _validate_quiz_item(raw, evidence_ids)
        if item is not None:
            items.append(item)
    return {"title": title, "questions": items, "rejected": len(raw_questions) - len(items)}


def parse_flashcard_response(
    content: str | None,
    evidence_refs: Sequence[str | UUID | Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Parse and validate a flashcard generation response.

    Returns ``None`` when the payload is not a JSON object with a ``cards``
    list. Otherwise returns ``{"cards": [validated cards], "rejected": int}``;
    cards missing a front/back or citing no evidence in ``evidence_refs`` are
    dropped and counted in ``rejected``.
    """
    payload = parse_json_object(content)
    if payload is None:
        return None
    raw_cards = payload.get("cards")
    if not isinstance(raw_cards, list):
        return None
    evidence_ids = _evidence_id_list(evidence_refs)
    cards: list[dict[str, Any]] = []
    for raw in raw_cards:
        if not isinstance(raw, Mapping):
            continue
        front = _clean_text(raw.get("front"))
        back = _clean_text(raw.get("back"))
        citations = _validated_citations(raw.get("evidence_chunk_ids"), evidence_ids)
        if front is None or back is None or citations is None:
            continue
        cards.append(
            {
                "front": front,
                "back": back,
                "concept": normalize_concept_name(raw.get("concept")),
                "evidence_chunk_ids": citations,
            }
        )
    return {"cards": cards, "rejected": len(raw_cards) - len(cards)}


def merge_usage(*usages: Mapping[str, Any] | None) -> dict[str, int]:
    """Sum numeric provider usage counters across attempts."""
    merged: dict[str, int] = {}
    for usage in usages:
        if not isinstance(usage, Mapping):
            continue
        for key, value in usage.items():
            if isinstance(value, int) and not isinstance(value, bool):
                merged[str(key)] = merged.get(str(key), 0) + value
    return merged


# ---------------------------------------------------------------------------
# Evidence selection


def _parse_id_filter(values: object, *, label: str) -> list[UUID]:
    """Validate an optional list of ids (at most 5), preserving order."""
    if values is None:
        return []
    if isinstance(values, (str, bytes, UUID)):
        raise InputError(f"{label.capitalize()} ids must be a list.")
    try:
        items = list(values)  # type: ignore[arg-type]
    except TypeError as exc:
        raise InputError(f"{label.capitalize()} ids must be a list.") from exc
    if len(items) > MAX_FILTER_IDS:
        raise InputError(f"Select at most {MAX_FILTER_IDS} {label}s.")
    result: list[UUID] = []
    seen: set[UUID] = set()
    for raw in items:
        try:
            value = as_uuid(raw)
        except (ValueError, AttributeError, TypeError) as exc:
            raise InputError(f"Invalid {label} id.") from exc
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


async def _resolve_requested_ids(
    conn: AsyncConnection,
    notebook_uuid: UUID,
    *,
    source_ids: object,
    concept_ids: object,
) -> tuple[list[UUID], list[UUID]]:
    """Validate optional source/concept filters and return ready sources + concepts.

    Explicit source ids and concept ids that are malformed raise ``InputError``;
    ids that do not belong to the notebook raise ``NotFoundError`` ("Source not
    found." / "Concept not found."). Sources belonging to the notebook but not
    in ``ready`` status are filtered out; if no ready source remains,
    ``NoSourcesError`` is raised by :func:`_select_evidence`.
    """
    requested_sources = _parse_id_filter(source_ids, label="source")
    requested_concepts = _parse_id_filter(concept_ids, label="concept")
    if requested_sources:
        cursor = await conn.execute(
            "SELECT id, status FROM sources WHERE notebook_id = %s AND id = ANY(%s::uuid[])",
            (notebook_uuid, requested_sources),
        )
        statuses = {str(row["id"]): row["status"] for row in await cursor.fetchall()}
        for source_uuid in requested_sources:
            if str(source_uuid) not in statuses:
                raise NotFoundError("Source not found.")
        ready_sources = [
            source_uuid
            for source_uuid in requested_sources
            if statuses.get(str(source_uuid)) == "ready"
        ]
    else:
        cursor = await conn.execute(
            """
            SELECT id FROM sources
            WHERE notebook_id = %s AND status = 'ready'
            ORDER BY created_at ASC, id ASC
            """,
            (notebook_uuid,),
        )
        ready_sources = [row["id"] for row in await cursor.fetchall()]
    if requested_concepts:
        cursor = await conn.execute(
            "SELECT id FROM concepts WHERE notebook_id = %s AND id = ANY(%s::uuid[])",
            (notebook_uuid, requested_concepts),
        )
        found = {str(row["id"]) for row in await cursor.fetchall()}
        for concept_uuid in requested_concepts:
            if str(concept_uuid) not in found:
                raise NotFoundError("Concept not found.")
    return ready_sources, requested_concepts


async def _select_evidence(
    conn: AsyncConnection,
    notebook_uuid: UUID,
    ready_sources: Sequence[UUID],
) -> list[dict[str, Any]]:
    """Select up to 12 evidence chunks, spread round-robin across ready sources.

    Sources are visited in the given order (requested order or creation time);
    chunks within a source are taken by ascending ordinal. Chunk text is capped
    at ``EVIDENCE_CHAR_LIMIT`` characters. Raises ``NoSourcesError`` when no
    ready source chunk exists.
    """
    if not ready_sources:
        raise NoSourcesError(NO_SOURCES_MESSAGE)
    cursor = await conn.execute(
        """
        SELECT c.id AS chunk_id, c.source_id, s.title AS source_title,
               c.heading, c.ordinal, c.text
        FROM chunks c
        JOIN sources s ON s.id = c.source_id
        WHERE c.notebook_id = %s AND s.status = 'ready'
          AND c.source_id = ANY(%s::uuid[])
        ORDER BY c.source_id ASC, c.ordinal ASC, c.id ASC
        """,
        (notebook_uuid, list(ready_sources)),
    )
    queues: dict[str, list[Mapping[str, Any]]] = {str(sid): [] for sid in ready_sources}
    for row in await cursor.fetchall():
        queues.setdefault(str(row["source_id"]), []).append(row)
    selected: list[dict[str, Any]] = []
    cursors = {key: 0 for key in queues}
    while len(selected) < MAX_EVIDENCE_CHUNKS:
        progressed = False
        for source_uuid in ready_sources:
            key = str(source_uuid)
            rows = queues.get(key, [])
            index = cursors[key]
            if index >= len(rows):
                continue
            progressed = True
            row = rows[index]
            cursors[key] = index + 1
            selected.append(
                {
                    "chunk_id": str(row["chunk_id"]),
                    "source_id": key,
                    "source_title": row["source_title"],
                    "heading": row["heading"] or "",
                    "ordinal": int(row["ordinal"]),
                    "text": str(row["text"] or "")[:EVIDENCE_CHAR_LIMIT],
                }
            )
            if len(selected) >= MAX_EVIDENCE_CHUNKS:
                break
        if not progressed:
            break
    if not selected:
        raise NoSourcesError(NO_SOURCES_MESSAGE)
    return selected


def _evidence_items(refs: Sequence[Mapping[str, Any]]) -> list[EvidenceItem]:
    return [
        EvidenceItem(
            chunk_id=ref["chunk_id"],
            source_title=ref["source_title"],
            heading=ref["heading"],
            text=ref["text"],
        )
        for ref in refs
    ]


async def _chat_once(provider: Provider, messages: Sequence[ChatMessage]) -> Any:
    try:
        return await provider.chat(messages)
    except ProviderError as exc:
        raise ProviderFailure(str(exc)) from exc


async def _request_valid_json[T](
    provider: Provider,
    messages: Sequence[ChatMessage],
    parse: Callable[[str], T | None],
    *,
    has_items: Callable[[T], bool],
    failure_message: str,
) -> tuple[T, dict[str, int], str]:
    """Call the provider, retrying once when parsing/validation yields no items.

    Returns ``(parsed, merged_usage, model)``. Raises ``ProviderFailure`` when
    both attempts fail validation; provider errors raise ``ProviderFailure``
    immediately (no retry on transport failures).
    """
    usages: list[Mapping[str, Any]] = []
    model = ""
    for _attempt in range(2):
        result = await _chat_once(provider, messages)
        usages.append(getattr(result, "usage", {}) or {})
        model = str(getattr(result, "model", "") or provider.chat_model)
        parsed = parse(result.content)
        if parsed is not None and has_items(parsed):
            return parsed, merge_usage(*usages), model
    raise ProviderFailure(failure_message)


# ---------------------------------------------------------------------------
# Quiz generation


async def generate_quiz(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    *,
    provider: Provider,
    settings: Settings,
    title: str | None = None,
    source_ids: Sequence[str | UUID] | None = None,
    concept_ids: Sequence[str | UUID] | None = None,
    question_count: int = 5,
    difficulty: str = "medium",
) -> dict[str, Any]:
    """Generate and persist one grounded quiz; returns its public detail."""
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    if difficulty not in QUIZ_DIFFICULTIES:
        raise InputError("Difficulty must be one of: easy, medium, hard.")
    max_questions = max(
        1, min(MAX_QUESTION_COUNT, int(getattr(settings, "quiz_max_questions", 10) or 10))
    )
    if isinstance(question_count, bool) or not isinstance(question_count, int):
        raise InputError("Question count must be a number.")
    if not 1 <= question_count <= max_questions:
        raise InputError(f"Question count must be between 1 and {max_questions}.")
    hint = title.strip()[:MAX_QUIZ_TITLE_CHARS] if isinstance(title, str) else None
    hint = hint or None
    ready_sources, concept_uuids = await _resolve_requested_ids(
        conn, notebook_uuid, source_ids=source_ids, concept_ids=concept_ids
    )
    refs = await _select_evidence(conn, notebook_uuid, ready_sources)
    evidence_ids = [ref["chunk_id"] for ref in refs]
    evidence = _evidence_items(refs)
    messages = build_quiz_messages(
        title_hint=hint,
        question_count=question_count,
        difficulty=difficulty,
        evidence=evidence,
    )

    def parse(content: str) -> dict[str, Any] | None:
        return parse_quiz_response(content, evidence_ids)

    parsed, usage, model = await _request_valid_json(
        provider,
        messages,
        parse,
        has_items=lambda payload: bool(payload["questions"]),
        failure_message=NO_QUIZ_MESSAGE,
    )
    items = parsed["questions"][:question_count]
    rejected_count = int(parsed["rejected"]) + max(0, len(parsed["questions"]) - len(items))
    quiz_title = parsed["title"] or hint
    if not quiz_title:
        first_title = refs[0]["source_title"] or "Untitled"
        quiz_title = f"Quiz: {first_title}"
    quiz_title = quiz_title.strip()[:MAX_QUIZ_TITLE_CHARS].strip() or "Quiz"
    contributing_sources: list[str] = []
    for ref in refs:
        if ref["source_id"] not in contributing_sources:
            contributing_sources.append(ref["source_id"])
    stored_concept_ids = [str(concept_uuid) for concept_uuid in concept_uuids]

    async with conn.transaction():
        cursor = await conn.execute(
            """
            INSERT INTO quizzes (
                notebook_id, title, difficulty, source_ids, concept_ids,
                prompt_version, provider, model, usage, rejected_count
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                notebook_uuid,
                quiz_title,
                difficulty,
                Jsonb(contributing_sources),
                Jsonb(stored_concept_ids),
                QUIZ_PROMPT_VERSION,
                provider.name,
                model,
                Jsonb(usage),
                rejected_count,
            ),
        )
        quiz_row = await cursor.fetchone()
        assert quiz_row is not None
        quiz_uuid = quiz_row["id"]
        for ordinal, item in enumerate(items, start=1):
            concept_id, _label = await ensure_concept(conn, notebook_uuid, item["concept"])
            await conn.execute(
                """
                INSERT INTO quiz_questions (
                    quiz_id, notebook_id, concept_id, ordinal, kind, prompt,
                    options, correct_option, reference_answer, explanation,
                    evidence_chunk_ids
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    quiz_uuid,
                    notebook_uuid,
                    concept_id,
                    ordinal,
                    item["kind"],
                    item["prompt"],
                    Jsonb(item["options"]),
                    item["correct_option"],
                    item["reference_answer"],
                    item["explanation"],
                    Jsonb(item["evidence_chunk_ids"]),
                ),
            )
    return await get_quiz(conn, notebook_uuid, quiz_uuid)


# ---------------------------------------------------------------------------
# Flashcard generation


async def generate_flashcards(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    *,
    provider: Provider,
    settings: Settings,
    source_ids: Sequence[str | UUID] | None = None,
    concept_ids: Sequence[str | UUID] | None = None,
    count: int = 5,
) -> dict[str, Any]:
    """Generate and persist grounded flashcards (initial FSRS state, due now).

    Returns ``{flashcards, count, rejected_count, usage}``. New cards have no
    reviews yet; the learner rates them later. Nothing is persisted when no
    valid card survives validation (after one retry).
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    max_cards = max(
        1, min(MAX_FLASHCARD_COUNT, int(getattr(settings, "flashcard_max_count", 10) or 10))
    )
    if isinstance(count, bool) or not isinstance(count, int):
        raise InputError("Flashcard count must be a number.")
    if not 1 <= count <= max_cards:
        raise InputError(f"Flashcard count must be between 1 and {max_cards}.")
    ready_sources, _concept_uuids = await _resolve_requested_ids(
        conn, notebook_uuid, source_ids=source_ids, concept_ids=concept_ids
    )
    refs = await _select_evidence(conn, notebook_uuid, ready_sources)
    evidence_ids = [ref["chunk_id"] for ref in refs]
    evidence = _evidence_items(refs)
    messages = build_flashcard_messages(count=count, evidence=evidence)

    def parse(content: str) -> dict[str, Any] | None:
        return parse_flashcard_response(content, evidence_ids)

    parsed, usage, model = await _request_valid_json(
        provider,
        messages,
        parse,
        has_items=lambda payload: bool(payload["cards"]),
        failure_message=NO_FLASHCARD_MESSAGE,
    )
    cards = parsed["cards"][:count]
    rejected_count = int(parsed["rejected"]) + max(0, len(parsed["cards"]) - len(cards))
    created_at = _utc_now()
    inserted: list[dict[str, Any]] = []
    async with conn.transaction():
        for item in cards:
            concept_id, label = await ensure_concept(conn, notebook_uuid, item["concept"])
            cursor = await conn.execute(
                """
                INSERT INTO flashcards (
                    notebook_id, concept_id, front, back, evidence_chunk_ids,
                    prompt_version, provider, model, fsrs_state, fsrs_step,
                    stability, difficulty, due_at, last_review_at, reps, lapses
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, notebook_id, concept_id, front, back, evidence_chunk_ids,
                          fsrs_state, fsrs_step, stability, difficulty, due_at,
                          last_review_at, reps, lapses, created_at
                """,
                (
                    notebook_uuid,
                    concept_id,
                    item["front"],
                    item["back"],
                    Jsonb(item["evidence_chunk_ids"]),
                    FLASHCARD_PROMPT_VERSION,
                    provider.name,
                    model,
                    1,
                    0,
                    None,
                    None,
                    created_at,
                    None,
                    0,
                    0,
                ),
            )
            row = await cursor.fetchone()
            assert row is not None
            row_with_concept = dict(row)
            row_with_concept["concept_name"] = label
            inserted.append(row_with_concept)
    flashcard_dicts = [card_dict(row, now=created_at) for row in inserted]
    return {
        "flashcards": flashcard_dicts,
        "count": len(flashcard_dicts),
        "rejected_count": rejected_count,
        "usage": usage,
    }
