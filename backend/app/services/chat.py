"""Grounded chat: retrieve evidence, validate citations, persist the turn."""

from __future__ import annotations

import time
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.api.schemas import ChatRequest
from app.config import Settings
from app.errors import (
    GroundedAnswerError,
    InputError,
    NoSourcesError,
    NotFoundError,
    ProviderFailure,
)
from app.providers.base import Provider, ProviderError
from app.rag.citations import InvalidCitations, InvalidModelOutput, validate_citations
from app.rag.prompt import PROMPT_VERSION, EvidenceBlock, build_messages
from app.rag.retrieval import RetrievalConfig, RetrievedChunk, retrieve_chunks
from app.serializers import iso
from app.services.notebooks import ensure_notebook

MAX_QUERY_CHARS = 4000
MAX_ATTEMPTS = 2
SNIPPET_CHARS = 240


def default_retrieval_config(settings: Settings) -> RetrievalConfig:
    return RetrievalConfig(
        mode="hybrid",
        vector_k=settings.vector_k,
        lexical_k=settings.lexical_k,
        rrf_k=settings.rrf_k,
        evidence_k=settings.evidence_k,
    )


def _snippet(text: str, limit: int = SNIPPET_CHARS) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _chunk_payload(evidence_id: str, chunk: RetrievedChunk) -> dict[str, Any]:
    return {
        "evidence_id": evidence_id,
        "chunk_id": chunk.chunk_id,
        "source_id": chunk.source_id,
        "source_title": chunk.source_title,
        "heading": chunk.heading,
        "ordinal": chunk.ordinal,
        "score": round(chunk.score, 6),
        "vector_rank": chunk.vector_rank,
        "lexical_rank": chunk.lexical_rank,
    }


async def run_chat(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    payload: ChatRequest,
    provider: Provider,
    settings: Settings,
    *,
    retrieval: RetrievalConfig | None = None,
) -> dict[str, Any]:
    """Answer one question over a notebook's ready sources and persist it."""
    started = time.perf_counter()
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    query = payload.query.strip()
    if not query:
        raise InputError("Question must not be empty.")
    if len(query) > MAX_QUERY_CHARS:
        raise InputError("Question is too long.")
    config = (retrieval or default_retrieval_config(settings)).validate()

    conversation_uuid: UUID | None = payload.conversation_id
    if conversation_uuid is not None:
        cursor = await conn.execute(
            "SELECT id, notebook_id FROM conversations WHERE id = %s",
            (conversation_uuid,),
        )
        row = await cursor.fetchone()
        if row is None:
            raise NotFoundError("Conversation not found.")
        if str(row["notebook_id"]) != str(notebook_uuid):
            raise InputError("Conversation does not belong to this notebook.")

    cursor = await conn.execute(
        """
        SELECT COUNT(*) AS ready_chunks
        FROM chunks c
        JOIN sources s ON s.id = c.source_id
        WHERE c.notebook_id = %s AND s.status = 'ready'
        """,
        (notebook_uuid,),
    )
    row = await cursor.fetchone()
    if not row or int(row["ready_chunks"]) == 0:
        raise NoSourcesError("Add a ready source before asking questions.")

    try:
        embedding = await provider.embed([query])
    except ProviderError as exc:
        raise ProviderFailure(str(exc)) from exc
    if len(embedding.vectors) != 1:
        raise ProviderFailure("Embedding provider returned an unexpected number of vectors.")
    dimensions = embedding.dimensions or len(embedding.vectors[0])

    retrieval_started = time.perf_counter()
    chunks = await retrieve_chunks(
        conn,
        str(notebook_uuid),
        query,
        embedding.vectors[0],
        config=config,
        embedding_model=provider.embedding_model,
        dimensions=dimensions,
    )
    retrieval_latency_ms = int((time.perf_counter() - retrieval_started) * 1000)
    if not chunks:
        raise NoSourcesError("No ready evidence matched this question.")

    blocks = [
        EvidenceBlock(
            evidence_id=f"E{index}",
            chunk_id=chunk.chunk_id,
            source_id=chunk.source_id,
            source_title=chunk.source_title,
            heading=chunk.heading,
            ordinal=chunk.ordinal,
            text=chunk.text,
        )
        for index, chunk in enumerate(chunks, 1)
    ]
    messages = build_messages(query, blocks)
    valid_ids = tuple(block.evidence_id for block in blocks)

    result = None
    parsed = None
    last_error: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            candidate = await provider.chat(messages)
        except ProviderError as exc:
            raise ProviderFailure(str(exc)) from exc
        result = candidate
        try:
            parsed = validate_citations(candidate.content, valid_ids)
            break
        except (InvalidModelOutput, InvalidCitations) as exc:
            last_error = exc
            parsed = None
            if attempt + 1 >= MAX_ATTEMPTS:
                break
    if parsed is None or result is None:
        raise GroundedAnswerError(
            "The model did not return a valid grounded answer with citations."
        ) from last_error
    assert result is not None

    chunk_by_evidence = {
        block.evidence_id: chunk for block, chunk in zip(blocks, chunks, strict=True)
    }
    citations: list[dict[str, Any]] = []
    for evidence_id in parsed.evidence_ids:
        chunk = chunk_by_evidence[evidence_id]
        citations.append(
            {
                "evidence_id": evidence_id,
                "chunk_id": chunk.chunk_id,
                "source_id": chunk.source_id,
                "source_title": chunk.source_title,
                "heading": chunk.heading,
                "ordinal": chunk.ordinal,
                "snippet": _snippet(chunk.text),
            }
        )

    retrieved_meta = [
        _chunk_payload(block.evidence_id, chunk)
        for block, chunk in zip(blocks, chunks, strict=True)
    ]
    config_meta: dict[str, object] = {
        **config.as_dict(),
        "embedding_model": provider.embedding_model,
        "embedding_dimensions": dimensions,
        "prompt_version": PROMPT_VERSION,
    }
    model = result.model or provider.chat_model
    latency_ms = int((time.perf_counter() - started) * 1000)
    title = " ".join(query.split())[:80]

    async with conn.transaction():
        if conversation_uuid is None:
            cursor = await conn.execute(
                "INSERT INTO conversations (notebook_id, title) VALUES (%s, %s) RETURNING id",
                (notebook_uuid, title),
            )
            row = await cursor.fetchone()
            conversation_uuid = row["id"]
        cursor = await conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content)
            VALUES (%s, 'user', %s)
            RETURNING id, created_at
            """,
            (conversation_uuid, query),
        )
        user_row = await cursor.fetchone()
        cursor = await conn.execute(
            """
            INSERT INTO messages (
                conversation_id, role, content, citations, insufficient_evidence,
                model, prompt_version, latency_ms, usage
            )
            VALUES (%s, 'assistant', %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, created_at
            """,
            (
                conversation_uuid,
                parsed.answer,
                Jsonb(citations),
                parsed.insufficient_evidence,
                model,
                PROMPT_VERSION,
                latency_ms,
                Jsonb(result.usage),
            ),
        )
        assistant_row = await cursor.fetchone()
        await conn.execute(
            """
            INSERT INTO retrieval_runs (
                conversation_id, message_id, notebook_id, query, config, retrieved, latency_ms
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                conversation_uuid,
                assistant_row["id"],
                notebook_uuid,
                query,
                Jsonb(config_meta),
                Jsonb(retrieved_meta),
                retrieval_latency_ms,
            ),
        )
        await conn.execute(
            "UPDATE conversations SET updated_at = now() WHERE id = %s",
            (conversation_uuid,),
        )

    user_message = {
        "id": str(user_row["id"]),
        "role": "user",
        "content": query,
        "citations": [],
        "insufficient_evidence": False,
        "created_at": iso(user_row["created_at"]),
        "model": None,
        "prompt_version": None,
        "latency_ms": None,
        "usage": None,
    }
    assistant_message = {
        "id": str(assistant_row["id"]),
        "role": "assistant",
        "content": parsed.answer,
        "citations": citations,
        "insufficient_evidence": parsed.insufficient_evidence,
        "created_at": iso(assistant_row["created_at"]),
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "latency_ms": latency_ms,
        "usage": result.usage,
    }
    return {
        "conversation_id": str(conversation_uuid),
        "user_message": user_message,
        "assistant_message": assistant_message,
        "retrieval": {
            "mode": config.mode,
            "retrieved_count": len(chunks),
            "chunks": retrieved_meta,
            "config": {
                "vector_k": config.vector_k,
                "lexical_k": config.lexical_k,
                "rrf_k": config.rrf_k,
            },
        },
        "provider": {
            "name": provider.name,
            "chat_model": model,
            "embedding_model": provider.embedding_model,
            "embedding_dimensions": dimensions,
        },
    }
