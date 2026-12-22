"""Study-loop services: sources, progress, plans, notes, cards, reviews.

Every public function takes an ``AsyncConnection`` first and is scoped to one
notebook (``ensure_notebook`` raises 404 for unknown notebooks). Functions that
write commit inside their own transaction; read helpers never write.

Reviews are learner-supplied only: this module never synthesizes a rating.
Mastery only changes when an attempt is recorded by :mod:`app.services.grading`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.config import Settings, secret_value
from app.constants import MAX_NOTE_CHARS
from app.errors import (
    InputError,
    NotFoundError,
    NotReadyError,
    ProviderFailure,
)
from app.providers.base import Provider, ProviderError
from app.rag.retrieval import RetrievalConfig, retrieve_chunks
from app.serializers import iso
from app.services import fsrs
from app.services.chat import default_retrieval_config
from app.services.notebooks import as_uuid, ensure_notebook

MAX_SOURCE_LIST = 50
MAX_READ_CHUNKS = 8
DEFAULT_READ_LIMIT = 4
MAX_SEARCH_K = 10
DEFAULT_SEARCH_K = 6
MAX_PROGRESS_CONCEPTS = 50
MAX_RECENT_ATTEMPTS = 5
MAX_DUE_FLASHCARDS = 50
MAX_ALL_FLASHCARDS = 200
MAX_NOTE_PAGE = 100
PLAN_MIN_MINUTES = 10
PLAN_MAX_MINUTES = 180
PLAN_QUIZ_QUESTION_COUNT = 5
MAX_PLAN_REVIEW_CARDS = 20
MAX_CONCEPT_NAME = 80
DEFAULT_CONCEPT_NAME = "General"
CITATION_SNIPPET_CHARS = 240
REDACTION_PLACEHOLDER = "[redacted]"


def _utc_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return fsrs.utc(now)


def _lookup_uuid(value: str | UUID, *, not_found: str) -> UUID:
    """Coerce an id for a lookup path; malformed ids are treated as missing."""
    try:
        return as_uuid(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise NotFoundError(not_found) from exc


def _filter_uuids(values: object, *, label: str) -> list[UUID]:
    """Validate an optional list of ids (max 5); empty/None means no filter."""
    if values is None:
        return []
    if isinstance(values, (str, bytes, UUID)):
        raise InputError(f"{label.capitalize()} ids must be a list.")
    try:
        items = list(values)  # type: ignore[arg-type]
    except TypeError as exc:
        raise InputError(f"{label.capitalize()} ids must be a list.") from exc
    if len(items) > 5:
        raise InputError(f"Select at most 5 {label}s.")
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


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def estimate_cost_usd(usage: Mapping[str, Any] | None, settings: Any) -> float | None:
    """Estimate USD cost for a token usage record from configured prices.

    Returns ``None`` when both prices are zero/unset (cost unknown). Otherwise
    returns ``{input_tokens: p, output_tokens: q}``; both zero with a configured
    price yields ``None`` as well. Rounded to 6 decimals.
    """
    input_price = float(getattr(settings, "price_input_usd_per_1m", 0.0) or 0.0)
    output_price = float(getattr(settings, "price_output_usd_per_1m", 0.0) or 0.0)
    if input_price <= 0 and output_price <= 0:
        return None
    usage = usage or {}
    input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    cost = input_tokens * input_price / 1_000_000 + output_tokens * output_price / 1_000_000
    return round(cost, 6)


async def list_source_rows(
    conn: AsyncConnection, notebook_id: str | UUID, limit: int = MAX_SOURCE_LIST
) -> list[dict[str, Any]]:
    """Return sources of a notebook ordered by creation time (capped at ``limit``)."""
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    page = max(1, min(MAX_SOURCE_LIST, int(limit)))
    cursor = await conn.execute(
        """
        SELECT s.id AS source_id, s.title, s.kind, s.status,
               COALESCE((s.metadata->>'chunk_count')::int, 0) AS chunk_count
        FROM sources s
        WHERE s.notebook_id = %s
        ORDER BY s.created_at ASC, s.id ASC
        LIMIT %s
        """,
        (notebook_uuid, page),
    )
    return [
        {
            "source_id": str(row["source_id"]),
            "title": row["title"],
            "kind": row["kind"],
            "status": row["status"],
            "chunk_count": int(row["chunk_count"] or 0),
        }
        for row in await cursor.fetchall()
    ]


# v2 canonical name; ``list_sources`` stays as the agent/tool-facing alias.
list_sources = list_source_rows


async def _select_source(
    conn: AsyncConnection, notebook_uuid: UUID, source_uuid: UUID
) -> Mapping[str, Any] | None:
    cursor = await conn.execute(
        "SELECT id, title, kind, status FROM sources WHERE id = %s AND notebook_id = %s",
        (source_uuid, notebook_uuid),
    )
    return await cursor.fetchone()


async def _chunk_page(
    conn: AsyncConnection,
    notebook_uuid: UUID,
    source_uuid: UUID,
    after_ordinal: int,
    limit: int,
) -> tuple[list[Mapping[str, Any]], int | None]:
    start = max(0, int(after_ordinal))
    page_size = max(1, min(MAX_READ_CHUNKS, int(limit)))
    cursor = await conn.execute(
        """
        SELECT id AS chunk_id, ordinal, heading, text
        FROM chunks
        WHERE source_id = %s AND notebook_id = %s AND ordinal >= %s
        ORDER BY ordinal ASC, id ASC
        LIMIT %s
        """,
        (source_uuid, notebook_uuid, start, page_size + 1),
    )
    rows = list(await cursor.fetchall())
    has_more = len(rows) > page_size
    rows = rows[:page_size]
    next_ordinal = int(rows[-1]["ordinal"]) + 1 if has_more and rows else None
    return rows, next_ordinal


async def read_source(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    source_id: str | UUID,
    *,
    after_ordinal: int = 0,
    limit: int = DEFAULT_READ_LIMIT,
) -> dict[str, Any]:
    """Read a page of chunks from one ready source.

    ``after_ordinal`` is an inclusive cursor: chunks with ``ordinal >= after_ordinal``
    are returned, ordered by ordinal. ``limit`` is clamped to 1..8.
    ``next_ordinal`` is the ordinal to pass next when more chunks remain, else
    ``None``. A source that is not ready yet raises ``NotReadyError``.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    source_uuid = _lookup_uuid(source_id, not_found="Source not found.")
    row = await _select_source(conn, notebook_uuid, source_uuid)
    if row is None:
        raise NotFoundError("Source not found.")
    if row["status"] != "ready":
        raise NotReadyError("Source is not ready yet.")
    rows, next_ordinal = await _chunk_page(conn, notebook_uuid, source_uuid, after_ordinal, limit)
    items = [
        {
            "chunk_id": str(chunk["chunk_id"]),
            "source_id": str(source_uuid),
            "ordinal": int(chunk["ordinal"]),
            "heading": chunk["heading"] or "",
            "text": chunk["text"],
        }
        for chunk in rows
    ]
    return {
        "source": {
            "source_id": str(row["id"]),
            "title": row["title"],
            "kind": row["kind"],
            "status": row["status"],
        },
        "items": items,
        "next_ordinal": next_ordinal,
    }


async def read_source_chunks(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    source_id: str | UUID,
    after_ordinal: int = 0,
    limit: int = DEFAULT_READ_LIMIT,
) -> dict[str, Any] | None:
    """Read a page of ready-source chunks, or ``None`` when the source is absent.

    Helper for the agent read tool and evals. Returns
    ``{source_id, items: [{chunk_id, ordinal, heading, text}], next_ordinal}``;
    unknown/foreign notebooks or source ids return ``None``. A source that
    exists but is not ready yields an empty item list. Only ``status='ready'``
    chunks are read.
    """
    try:
        notebook_uuid = await ensure_notebook(conn, notebook_id)
    except NotFoundError:
        return None
    try:
        source_uuid = as_uuid(source_id)
    except (ValueError, AttributeError, TypeError):
        return None
    row = await _select_source(conn, notebook_uuid, source_uuid)
    if row is None:
        return None
    if row["status"] != "ready":
        return {"source_id": str(source_uuid), "items": [], "next_ordinal": None}
    rows, next_ordinal = await _chunk_page(conn, notebook_uuid, source_uuid, after_ordinal, limit)
    items = [
        {
            "chunk_id": str(chunk["chunk_id"]),
            "ordinal": int(chunk["ordinal"]),
            "heading": chunk["heading"] or "",
            "text": chunk["text"],
        }
        for chunk in rows
    ]
    return {"source_id": str(source_uuid), "items": items, "next_ordinal": next_ordinal}


async def search_sources(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    query: str,
    *,
    provider: Provider,
    settings: Settings,
    k: int = DEFAULT_SEARCH_K,
) -> list[dict[str, Any]]:
    """Hybrid-search a notebook's ready chunks for the study agent.

    Returns rows with the full chunk text (callers truncate for prompts). No
    hits or no ready chunks is an empty list, not an error. An empty query
    raises ``InputError``; provider errors raise ``ProviderFailure``.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    if not isinstance(query, str):
        raise InputError("Search query must be a string.")
    cleaned = query.strip()
    if not cleaned:
        raise InputError("Search query must not be empty.")
    if len(cleaned) > 4000:
        raise InputError("Search query is too long.")
    cursor = await conn.execute(
        """
        SELECT count(*) AS ready_chunks
        FROM chunks c
        JOIN sources s ON s.id = c.source_id
        WHERE c.notebook_id = %s AND s.status = 'ready'
        """,
        (notebook_uuid,),
    )
    row = await cursor.fetchone()
    if not row or int(row["ready_chunks"]) == 0:
        return []
    page_k = max(1, min(MAX_SEARCH_K, int(k)))
    try:
        embedding = await provider.embed([cleaned])
    except ProviderError as exc:
        raise ProviderFailure(str(exc)) from exc
    if len(embedding.vectors) != 1:
        raise ProviderFailure("Embedding provider returned an unexpected number of vectors.")
    dimensions = embedding.dimensions or len(embedding.vectors[0])
    base = default_retrieval_config(settings)
    config = RetrievalConfig(
        mode=base.mode,
        vector_k=base.vector_k,
        lexical_k=base.lexical_k,
        rrf_k=base.rrf_k,
        evidence_k=page_k,
    )
    chunks = await retrieve_chunks(
        conn,
        str(notebook_uuid),
        cleaned,
        embedding.vectors[0],
        config=config,
        embedding_model=provider.embedding_model,
        dimensions=dimensions,
    )
    return [
        {
            "chunk_id": chunk.chunk_id,
            "source_id": chunk.source_id,
            "source_title": chunk.source_title,
            "heading": chunk.heading or "",
            "ordinal": chunk.ordinal,
            "text": chunk.text,
            "score": round(chunk.score, 6),
        }
        for chunk in chunks
    ]


async def get_chunk_refs(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    chunk_ids: Sequence[str | UUID],
) -> list[dict[str, Any]]:
    """Resolve chunk ids to metadata rows, notebook-scoped, ready sources only.

    Returns ``{chunk_id, source_id, source_title, heading, ordinal, text}`` rows
    in the caller's order (deduplicated). Unknown, malformed, cross-notebook,
    or non-ready-source ids are skipped so callers can resolve citation
    registries safely.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    ordered: list[UUID] = []
    seen: set[UUID] = set()
    for raw in chunk_ids or ():
        try:
            chunk_uuid = raw if isinstance(raw, UUID) else UUID(str(raw))
        except (ValueError, AttributeError, TypeError):
            continue
        if chunk_uuid not in seen:
            seen.add(chunk_uuid)
            ordered.append(chunk_uuid)
    if not ordered:
        return []
    cursor = await conn.execute(
        """
        SELECT c.id AS chunk_id, c.source_id, s.title AS source_title,
               c.heading, c.ordinal, c.text
        FROM chunks c
        JOIN sources s ON s.id = c.source_id
        WHERE c.notebook_id = %s AND s.status = 'ready' AND c.id = ANY(%s::uuid[])
        """,
        (notebook_uuid, ordered),
    )
    by_id = {str(row["chunk_id"]): row for row in await cursor.fetchall()}
    refs: list[dict[str, Any]] = []
    for chunk_uuid in ordered:
        row = by_id.get(str(chunk_uuid))
        if row is None:
            continue
        refs.append(
            {
                "chunk_id": str(row["chunk_id"]),
                "source_id": str(row["source_id"]),
                "source_title": row["source_title"],
                "heading": row["heading"] or "",
                "ordinal": int(row["ordinal"]),
                "text": row["text"],
            }
        )
    return refs


# Backwards-friendly alias used by some callers that refer to "chunks".
get_chunks = get_chunk_refs


async def get_progress(conn: AsyncConnection, notebook_id: str | UUID) -> dict[str, Any]:
    """Aggregate study progress for a notebook from recorded rows only."""
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    cursor = await conn.execute(
        """
        SELECT
            (SELECT count(*) FROM flashcards
              WHERE notebook_id = %s AND due_at <= now()) AS due_cards,
            (SELECT count(*) FROM flashcards WHERE notebook_id = %s) AS total_cards,
            (SELECT count(*) FROM quizzes WHERE notebook_id = %s) AS quiz_count,
            (SELECT count(*) FROM attempts WHERE notebook_id = %s) AS attempt_count,
            (SELECT count(*) FROM attempts
              WHERE notebook_id = %s AND correct) AS correct_count
        """,
        (notebook_uuid,) * 5,
    )
    totals = await cursor.fetchone()
    assert totals is not None  # aggregate query always returns one row
    attempt_count = int(totals["attempt_count"])
    correct_count = int(totals["correct_count"])
    accuracy = round(correct_count / attempt_count, 4) if attempt_count else None

    cursor = await conn.execute(
        """
        SELECT a.id AS attempt_id, qz.id AS quiz_id, qz.title AS quiz_title,
               q.id AS question_id, q.prompt AS question_prompt,
               a.user_answer, a.correct, a.score, a.graded_by, a.source,
               a.created_at
        FROM attempts a
        JOIN quiz_questions q ON q.id = a.question_id
        JOIN quizzes qz ON qz.id = q.quiz_id
        WHERE a.notebook_id = %s
        ORDER BY a.created_at DESC, a.id DESC
        LIMIT %s
        """,
        (notebook_uuid, MAX_RECENT_ATTEMPTS),
    )
    recent_attempts = [
        {
            "attempt_id": str(row["attempt_id"]),
            "quiz_id": str(row["quiz_id"]),
            "quiz_title": row["quiz_title"],
            "question_id": str(row["question_id"]),
            "question_prompt": row["question_prompt"],
            "user_answer": row["user_answer"],
            "correct": bool(row["correct"]),
            "score": float(row["score"]),
            "graded_by": row["graded_by"],
            "source": row["source"],
            "created_at": iso(row["created_at"]),
        }
        for row in await cursor.fetchall()
    ]

    cursor = await conn.execute(
        """
        SELECT c.id AS concept_id, c.name,
               COALESCE(m.mastery, 0) AS mastery,
               COALESCE(m.attempt_count, 0) AS attempt_count,
               COALESCE(m.correct_count, 0) AS correct_count,
               (SELECT count(*) FROM flashcards f
                 WHERE f.concept_id = c.id AND f.due_at <= now()) AS due_cards,
               m.last_attempt_at
        FROM concepts c
        LEFT JOIN concept_mastery m ON m.concept_id = c.id
        WHERE c.notebook_id = %s
        ORDER BY COALESCE(m.mastery, 0) ASC, c.name ASC, c.id ASC
        LIMIT %s
        """,
        (notebook_uuid, MAX_PROGRESS_CONCEPTS),
    )
    concepts = [
        {
            "concept_id": str(row["concept_id"]),
            "name": row["name"],
            "mastery": float(row["mastery"]),
            "attempt_count": int(row["attempt_count"]),
            "correct_count": int(row["correct_count"]),
            "due_cards": int(row["due_cards"]),
            "last_attempt_at": iso(row["last_attempt_at"]),
        }
        for row in await cursor.fetchall()
    ]
    return {
        "due_cards": int(totals["due_cards"]),
        "total_cards": int(totals["total_cards"]),
        "quiz_count": int(totals["quiz_count"]),
        "attempt_count": attempt_count,
        "correct_count": correct_count,
        "accuracy": accuracy,
        "concepts": concepts,
        "recent_attempts": recent_attempts,
    }


async def plan_study_session(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    *,
    minutes: int = 30,
) -> dict[str, Any]:
    """Build a deterministic, read-only study plan for one session.

    ``minutes`` is clamped to 10..180. Steps: ``review_cards`` when cards are
    due (count capped at 20), a ``quiz`` step targeting the newest quiz when
    one exists (else a read-only suggestion to generate one), ``read_source``
    for the earliest ready source when one exists, and a ``reflection`` step
    that is always present. Minutes are allocated by fixed weights (review 2,
    quiz 3, read 2, reflection 1), floored per step, with the remainder
    distributed in step order, so every step gets at least one minute and the
    step minutes sum to the clamped total. Read-only.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    if isinstance(minutes, bool):
        raise InputError("Minutes must be a number.")
    try:
        requested = int(minutes)
    except (TypeError, ValueError) as exc:
        raise InputError("Minutes must be a number.") from exc
    total_minutes = max(PLAN_MIN_MINUTES, min(PLAN_MAX_MINUTES, requested))

    cursor = await conn.execute(
        "SELECT count(*) AS due FROM flashcards WHERE notebook_id = %s AND due_at <= now()",
        (notebook_uuid,),
    )
    due_row = await cursor.fetchone()
    due_cards = int(due_row["due"]) if due_row is not None else 0

    cursor = await conn.execute(
        """
        SELECT id AS quiz_id, title
        FROM quizzes
        WHERE notebook_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT 1
        """,
        (notebook_uuid,),
    )
    quiz = await cursor.fetchone()

    cursor = await conn.execute(
        """
        SELECT id AS source_id, title
        FROM sources
        WHERE notebook_id = %s AND status = 'ready'
        ORDER BY created_at ASC, id ASC
        LIMIT 1
        """,
        (notebook_uuid,),
    )
    source = await cursor.fetchone()

    steps: list[dict[str, Any]] = []
    weights: list[int] = []
    if due_cards > 0:
        steps.append(
            {
                "kind": "review_cards",
                "title": "Review due flashcards",
                "count": min(due_cards, MAX_PLAN_REVIEW_CARDS),
                "reason": f"{due_cards} flashcard(s) are due for review right now.",
            }
        )
        weights.append(2)
    if quiz is not None:
        steps.append(
            {
                "kind": "quiz",
                "title": f"Quiz: {quiz['title']}",
                "target_id": str(quiz["quiz_id"]),
                "count": PLAN_QUIZ_QUESTION_COUNT,
                "reason": "Practice with a quiz generated from your sources.",
            }
        )
    else:
        steps.append(
            {
                "kind": "quiz",
                "title": "Generate a quiz",
                "count": PLAN_QUIZ_QUESTION_COUNT,
                "reason": "No quiz exists yet; generate one from your sources to check recall.",
            }
        )
    weights.append(3)
    if source is not None:
        steps.append(
            {
                "kind": "read_source",
                "title": f"Read: {source['title']}",
                "target_id": str(source["source_id"]),
                "reason": "Revisit the source material to fill gaps and check details.",
            }
        )
        weights.append(2)
    steps.append(
        {
            "kind": "reflection",
            "title": "Reflect and summarize",
            "reason": "Consolidate what you studied and note open questions.",
        }
    )
    weights.append(1)

    total_weight = sum(weights)
    allocations = [max(1, (total_minutes * weight) // total_weight) for weight in weights]
    remainder = total_minutes - sum(allocations)
    position = 0
    while remainder > 0:
        allocations[position % len(allocations)] += 1
        remainder -= 1
        position += 1
    if remainder < 0:
        for index in sorted(range(len(allocations)), key=lambda i: (-allocations[i], i)):
            while remainder < 0 and allocations[index] > 1:
                allocations[index] -= 1
                remainder += 1
    for step, allocation in zip(steps, allocations, strict=True):
        step["minutes"] = allocation
    return {"minutes": total_minutes, "steps": steps}


def _snippet(text: object) -> str:
    compact = " ".join(str(text or "").split())
    if len(compact) <= CITATION_SNIPPET_CHARS:
        return compact
    return compact[: CITATION_SNIPPET_CHARS - 1].rstrip() + "…"


def _citations(
    evidence_ids: Sequence[str], refs_by_id: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    for chunk_id in evidence_ids:
        ref = refs_by_id.get(chunk_id)
        if ref is None:
            continue
        citations.append(
            {
                "chunk_id": ref["chunk_id"],
                "source_id": ref["source_id"],
                "source_title": ref["source_title"],
                "heading": ref["heading"],
                "ordinal": ref["ordinal"],
                "snippet": _snippet(ref["text"]),
            }
        )
    return citations


def _note_dict(
    row: Mapping[str, Any],
    refs_by_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    evidence = row.get("evidence_chunk_ids")
    evidence_ids = [str(item) for item in evidence] if isinstance(evidence, list) else []
    run_id = row.get("run_id")
    return {
        "id": str(row["id"]),
        "notebook_id": str(row["notebook_id"]),
        "content": row["content"],
        "evidence_chunk_ids": evidence_ids,
        "citations": _citations(evidence_ids, refs_by_id or {}),
        "created_by": row["created_by"],
        "run_id": str(run_id) if run_id is not None else None,
        "created_at": iso(row["created_at"]),
    }


def _redaction_terms(settings: Any) -> list[str]:
    terms: list[str] = []
    for attr in ("llm_api_key", "embedding_api_key"):
        value = secret_value(getattr(settings, attr, None))
        if value:
            terms.append(value)
    raw_terms = getattr(settings, "secret_redaction_terms", "") or ""
    for piece in str(raw_terms).split(","):
        term = piece.strip()
        if len(term) >= 4:
            terms.append(term)
    return sorted(set(terms), key=len, reverse=True)


def redact_text(text: str, settings: Any) -> str:
    """Replace configured secrets and extra redaction terms in ``text``."""
    result = text
    for term in _redaction_terms(settings):
        if term in result:
            result = result.replace(term, REDACTION_PLACEHOLDER)
    return result


async def _validated_chunk_ids(
    conn: AsyncConnection,
    notebook_uuid: UUID,
    chunk_ids: Iterable[str | UUID],
    *,
    message: str,
) -> list[str]:
    ids: list[UUID] = []
    seen: set[UUID] = set()
    for raw in chunk_ids:
        try:
            chunk_uuid = raw if isinstance(raw, UUID) else UUID(str(raw))
        except (ValueError, AttributeError, TypeError) as exc:
            raise InputError(message) from exc
        if chunk_uuid not in seen:
            seen.add(chunk_uuid)
            ids.append(chunk_uuid)
    if not ids:
        return []
    cursor = await conn.execute(
        "SELECT id FROM chunks WHERE notebook_id = %s AND id = ANY(%s::uuid[])",
        (notebook_uuid, ids),
    )
    found = {str(row["id"]) for row in await cursor.fetchall()}
    if len(found) != len(ids):
        raise InputError(message)
    return [str(chunk_uuid) for chunk_uuid in ids]


async def create_note(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    *,
    content: str,
    evidence_chunk_ids: Iterable[str | UUID] | None = None,
    created_by: str = "learner",
    run_id: str | UUID | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Persist a study note with resolved citations.

    ``content`` is stripped, capped at 4000 characters, and redacted against
    configured provider keys plus ``secret_redaction_terms``. Each evidence
    chunk id must reference a chunk in this notebook (else ``InputError``);
    ``run_id``, when given, must be an agent run of this notebook. A note never
    changes mastery or review state.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    if not isinstance(content, str):
        raise InputError("Note content must be a string.")
    cleaned = content.strip()
    if not cleaned:
        raise InputError("Note content must not be empty.")
    if len(cleaned) > MAX_NOTE_CHARS:
        raise InputError(f"Note content exceeds the {MAX_NOTE_CHARS} character limit.")
    if created_by not in ("agent", "learner"):
        raise InputError("Note author must be 'agent' or 'learner'.")
    effective_settings = settings if settings is not None else Settings()
    cleaned = redact_text(cleaned, effective_settings)[:MAX_NOTE_CHARS]
    evidence_ids = await _validated_chunk_ids(
        conn,
        notebook_uuid,
        evidence_chunk_ids or (),
        message="Note evidence must reference chunks in this notebook.",
    )
    run_uuid: UUID | None = None
    if run_id is not None:
        try:
            run_uuid = as_uuid(run_id)
        except (ValueError, AttributeError, TypeError) as exc:
            raise InputError("Agent run not found.") from exc
        cursor = await conn.execute(
            "SELECT id FROM agent_runs WHERE id = %s AND notebook_id = %s",
            (run_uuid, notebook_uuid),
        )
        if await cursor.fetchone() is None:
            raise InputError("Agent run not found.")
    async with conn.transaction():
        cursor = await conn.execute(
            """
            INSERT INTO notes (notebook_id, content, evidence_chunk_ids, created_by, run_id)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, notebook_id, content, evidence_chunk_ids, created_by,
                      run_id, created_at
            """,
            (notebook_uuid, cleaned, Jsonb(evidence_ids), created_by, run_uuid),
        )
        row = await cursor.fetchone()
    assert row is not None  # INSERT ... RETURNING always yields a row
    refs = await get_chunk_refs(conn, notebook_uuid, evidence_ids)
    return _note_dict(row, {ref["chunk_id"]: ref for ref in refs})


async def list_notes(
    conn: AsyncConnection, notebook_id: str | UUID, limit: int = 50
) -> list[dict[str, Any]]:
    """List notes of a notebook, newest first (limit clamped to 1..100), with citations."""
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    page = max(1, min(MAX_NOTE_PAGE, int(limit)))
    cursor = await conn.execute(
        """
        SELECT id, notebook_id, content, evidence_chunk_ids, created_by, run_id, created_at
        FROM notes
        WHERE notebook_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT %s
        """,
        (notebook_uuid, page),
    )
    rows = list(await cursor.fetchall())
    all_evidence: list[str] = []
    for row in rows:
        evidence = row.get("evidence_chunk_ids")
        if isinstance(evidence, list):
            all_evidence.extend(str(item) for item in evidence)
    refs = await get_chunk_refs(conn, notebook_uuid, all_evidence)
    refs_by_id = {ref["chunk_id"]: ref for ref in refs}
    return [_note_dict(row, refs_by_id) for row in rows]


def _question_public(row: Mapping[str, Any]) -> dict[str, Any]:
    options: list[str] = []
    raw_options = row.get("options")
    if row["kind"] == "mcq" and isinstance(raw_options, list):
        options = [str(item) for item in raw_options]
    concept_id = row.get("concept_id")
    concept_name = row.get("concept_name")
    evidence = row.get("evidence_chunk_ids")
    return {
        "id": str(row["id"]),
        "ordinal": int(row["ordinal"]),
        "kind": row["kind"],
        "prompt": row["prompt"],
        "options": options,
        "concept_id": str(concept_id) if concept_id is not None else None,
        "concept_name": concept_name if concept_name is not None else None,
        "evidence_chunk_ids": (
            [str(item) for item in evidence] if isinstance(evidence, list) else []
        ),
    }


async def list_quizzes(conn: AsyncConnection, notebook_id: str | UUID) -> list[dict[str, Any]]:
    """List quizzes of a notebook newest first with question counts."""
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    cursor = await conn.execute(
        """
        SELECT qz.id, qz.title, qz.difficulty, qz.source_ids, qz.concept_ids,
               qz.prompt_version, qz.provider, qz.model,
               (SELECT count(*) FROM quiz_questions q WHERE q.quiz_id = qz.id)
                   AS question_count,
               qz.created_at
        FROM quizzes qz
        WHERE qz.notebook_id = %s
        ORDER BY qz.created_at DESC, qz.id DESC
        """,
        (notebook_uuid,),
    )
    return [
        {
            "id": str(row["id"]),
            "title": row["title"],
            "difficulty": row["difficulty"],
            "question_count": int(row["question_count"]),
            "source_ids": _string_list(row["source_ids"]),
            "concept_ids": _string_list(row["concept_ids"]),
            "prompt_version": row["prompt_version"],
            "provider": row["provider"],
            "model": row["model"],
            "created_at": iso(row["created_at"]),
        }
        for row in await cursor.fetchall()
    ]


async def get_quiz(
    conn: AsyncConnection, notebook_id: str | UUID, quiz_id: str | UUID
) -> dict[str, Any]:
    """Return a quiz's public detail (no answer fields or explanations)."""
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    quiz_uuid = _lookup_uuid(quiz_id, not_found="Quiz not found.")
    cursor = await conn.execute(
        """
        SELECT id, notebook_id, title, difficulty, source_ids, concept_ids,
               prompt_version, provider, model, rejected_count, usage, created_at
        FROM quizzes
        WHERE id = %s AND notebook_id = %s
        """,
        (quiz_uuid, notebook_uuid),
    )
    row = await cursor.fetchone()
    if row is None:
        raise NotFoundError("Quiz not found.")
    cursor = await conn.execute(
        """
        SELECT q.id, q.ordinal, q.kind, q.prompt, q.options, q.concept_id,
               c.name AS concept_name, q.evidence_chunk_ids
        FROM quiz_questions q
        LEFT JOIN concepts c ON c.id = q.concept_id
        WHERE q.quiz_id = %s AND q.notebook_id = %s
        ORDER BY q.ordinal ASC, q.id ASC
        """,
        (quiz_uuid, notebook_uuid),
    )
    questions = [_question_public(question) for question in await cursor.fetchall()]
    usage = row["usage"] if isinstance(row["usage"], dict) else {}
    return {
        "id": str(row["id"]),
        "notebook_id": str(row["notebook_id"]),
        "title": row["title"],
        "difficulty": row["difficulty"],
        "source_ids": _string_list(row["source_ids"]),
        "concept_ids": _string_list(row["concept_ids"]),
        "prompt_version": row["prompt_version"],
        "provider": row["provider"],
        "model": row["model"],
        "question_count": len(questions),
        "rejected_count": int(row["rejected_count"] or 0),
        "usage": usage,
        "created_at": iso(row["created_at"]),
        "questions": questions,
    }


async def ensure_question_in_quiz(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    quiz_id: str | UUID,
    question_id: str | UUID,
) -> None:
    """Verify a quiz exists in the notebook and the question belongs to it."""
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    quiz_uuid = _lookup_uuid(quiz_id, not_found="Quiz not found.")
    question_uuid = _lookup_uuid(question_id, not_found="Question not found.")
    cursor = await conn.execute(
        "SELECT id FROM quizzes WHERE id = %s AND notebook_id = %s",
        (quiz_uuid, notebook_uuid),
    )
    if await cursor.fetchone() is None:
        raise NotFoundError("Quiz not found.")
    cursor = await conn.execute(
        """
        SELECT id FROM quiz_questions
        WHERE id = %s AND quiz_id = %s AND notebook_id = %s
        """,
        (question_uuid, quiz_uuid, notebook_uuid),
    )
    if await cursor.fetchone() is None:
        raise NotFoundError("Question not found.")


_CARD_SELECT = """
SELECT f.id, f.notebook_id, f.concept_id, c.name AS concept_name, f.front, f.back,
       f.evidence_chunk_ids, f.fsrs_state, f.fsrs_step, f.stability, f.difficulty,
       f.due_at, f.last_review_at, f.reps, f.lapses, f.created_at
FROM flashcards f
LEFT JOIN concepts c ON c.id = f.concept_id
"""


def _optional_float(value: object) -> float | None:
    return float(value) if value is not None else None


def card_dict(row: Mapping[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """Serialize one flashcard row (joined with its concept) to the public shape."""
    reference = _utc_now(now)
    evidence = row.get("evidence_chunk_ids")
    due_at = row.get("due_at")
    concept_id = row.get("concept_id")
    concept_name = row.get("concept_name")
    state_value = row["fsrs_state"] if "fsrs_state" in row else row.get("state")
    step_value = row["fsrs_step"] if "fsrs_step" in row else row.get("step")
    return {
        "id": str(row["id"]),
        "notebook_id": str(row["notebook_id"]),
        "concept_id": str(concept_id) if concept_id is not None else None,
        "concept_name": str(concept_name) if concept_name is not None else None,
        "front": row["front"],
        "back": row["back"],
        "evidence_chunk_ids": (
            [str(item) for item in evidence] if isinstance(evidence, list) else []
        ),
        "state": int(state_value or 1),
        "step": int(step_value) if step_value is not None else None,
        "stability": _optional_float(row.get("stability")),
        "difficulty": _optional_float(row.get("difficulty")),
        "due_at": iso(due_at),
        "last_review_at": iso(row.get("last_review_at")),
        "reps": int(row.get("reps") or 0),
        "lapses": int(row.get("lapses") or 0),
        "created_at": iso(row.get("created_at")),
        "due": bool(isinstance(due_at, datetime) and fsrs.utc(due_at) <= reference),
    }


async def _flashcard_counts(
    conn: AsyncConnection, notebook_uuid: UUID, reference: datetime
) -> tuple[int, int]:
    cursor = await conn.execute(
        """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE due_at <= %s) AS due
        FROM flashcards
        WHERE notebook_id = %s
        """,
        (reference, notebook_uuid),
    )
    row = await cursor.fetchone()
    assert row is not None  # aggregate query always returns one row
    return int(row["due"]), int(row["total"])


async def list_flashcards(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    *,
    due_only: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """List flashcards ordered by due time; returns ``{cards, due_count, total_count}``.

    ``due_only`` limits cards to due ones (up to 50); otherwise all cards are
    returned (up to 200). Order is ``due_at ASC, created_at ASC``.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    reference = _utc_now(now)
    if due_only:
        cursor = await conn.execute(
            f"""{_CARD_SELECT}
            WHERE f.notebook_id = %s AND f.due_at <= %s
            ORDER BY f.due_at ASC, f.created_at ASC, f.id ASC
            LIMIT %s
            """,
            (notebook_uuid, reference, MAX_DUE_FLASHCARDS),
        )
    else:
        cursor = await conn.execute(
            f"""{_CARD_SELECT}
            WHERE f.notebook_id = %s
            ORDER BY f.due_at ASC, f.created_at ASC, f.id ASC
            LIMIT %s
            """,
            (notebook_uuid, MAX_ALL_FLASHCARDS),
        )
    cards = [card_dict(row, now=reference) for row in await cursor.fetchall()]
    due_count, total_count = await _flashcard_counts(conn, notebook_uuid, reference)
    return {"cards": cards, "due_count": due_count, "total_count": total_count}


async def review_flashcard(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    flashcard_id: str | UUID,
    rating: int,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record one learner rating (1..4), schedule the card, and log the review.

    Ratings are learner-supplied only: this function never synthesizes one.
    The flashcard update, the ``reviews`` insert, and the state snapshots share
    one transaction. Returns ``{flashcard, interval_days, due_count, total_count}``.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    card_uuid = _lookup_uuid(flashcard_id, not_found="Flashcard not found.")
    cursor = await conn.execute(
        f"{_CARD_SELECT} WHERE f.id = %s AND f.notebook_id = %s",
        (card_uuid, notebook_uuid),
    )
    row = await cursor.fetchone()
    if row is None:
        raise NotFoundError("Flashcard not found.")
    fsrs.rating_name(rating)  # validates 1..4 (raises InputError)
    reviewed_at = _utc_now(now)
    card_after, state_before, state_after, interval_days = fsrs.schedule(row, rating, reviewed_at)
    due_at = fsrs.utc(card_after.due)
    async with conn.transaction():
        cursor = await conn.execute(
            """
            UPDATE flashcards
            SET fsrs_state = %s, fsrs_step = %s, stability = %s, difficulty = %s,
                due_at = %s, last_review_at = %s, reps = %s, lapses = %s
            WHERE id = %s AND notebook_id = %s
            RETURNING id, notebook_id, concept_id, front, back, evidence_chunk_ids,
                      fsrs_state, fsrs_step, stability, difficulty, due_at,
                      last_review_at, reps, lapses, created_at
            """,
            (
                state_after["state"],
                state_after["step"],
                state_after["stability"],
                state_after["difficulty"],
                due_at,
                reviewed_at,
                state_after["reps"],
                state_after["lapses"],
                card_uuid,
                notebook_uuid,
            ),
        )
        updated = await cursor.fetchone()
        cursor = await conn.execute(
            """
            INSERT INTO reviews (
                flashcard_id, notebook_id, rating, state_before, state_after,
                interval_days, reviewed_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                card_uuid,
                notebook_uuid,
                rating,
                Jsonb(state_before),
                Jsonb(state_after),
                interval_days,
                reviewed_at,
            ),
        )
        review_row = await cursor.fetchone()
    assert updated is not None and review_row is not None
    updated_with_concept = dict(updated)
    updated_with_concept["concept_name"] = row["concept_name"]
    due_count, total_count = await _flashcard_counts(conn, notebook_uuid, reviewed_at)
    return {
        "flashcard": card_dict(updated_with_concept, now=reviewed_at),
        "interval_days": interval_days,
        "due_count": due_count,
        "total_count": total_count,
    }


def normalize_concept_name(name: object) -> str:
    """Normalize a concept label: collapse whitespace, cap at 80, default ``General``."""
    cleaned = " ".join(str(name or "").split())[:MAX_CONCEPT_NAME].strip()
    return cleaned or DEFAULT_CONCEPT_NAME


async def ensure_concept(
    conn: AsyncConnection, notebook_id: str | UUID, name: object = None
) -> tuple[UUID, str]:
    """Find or create a concept by normalized name and ensure its mastery row.

    The label is whitespace-collapsed, capped at 80 characters, and falls back
    to ``"General"`` when empty. Returns ``(concept_id, label)``. Callers that
    need atomicity with other writes must already be inside a transaction.
    """
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    label = normalize_concept_name(name)
    await conn.execute(
        """
        INSERT INTO concepts (notebook_id, name)
        VALUES (%s, %s)
        ON CONFLICT (notebook_id, name) DO NOTHING
        """,
        (notebook_uuid, label),
    )
    cursor = await conn.execute(
        "SELECT id FROM concepts WHERE notebook_id = %s AND name = %s",
        (notebook_uuid, label),
    )
    row = await cursor.fetchone()
    assert row is not None
    concept_id: UUID = row["id"]
    await conn.execute(
        """
        INSERT INTO concept_mastery (concept_id, notebook_id)
        VALUES (%s, %s)
        ON CONFLICT (concept_id) DO NOTHING
        """,
        (concept_id, notebook_uuid),
    )
    return concept_id, label
