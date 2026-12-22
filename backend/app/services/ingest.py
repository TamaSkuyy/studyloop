"""Source ingestion: validate, fetch, chunk, embed, and persist.

Validation errors (bad input, oversize text, non-public URLs) raise 4xx domain
errors. Processing failures (fetch errors, provider errors) still create the
source row but mark it ``failed`` with a safe error message and no chunks.
"""

from __future__ import annotations

import hashlib
import logging
from urllib.parse import urlsplit
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.api.schemas import SourceCreate
from app.errors import InputError, PayloadTooLargeError
from app.providers.base import Provider, ProviderError
from app.rag.chunking import CHUNKER_VERSION, chunk_document
from app.rag.fetch import FetchError, UrlValidationError, fetch_url, validate_public_url
from app.rag.retrieval import vector_to_pg_literal
from app.rag.text import first_heading, normalize_text
from app.serializers import source_dict
from app.services.notebooks import ensure_notebook

logger = logging.getLogger(__name__)

MAX_SOURCE_CHARS = 1_000_000
MAX_ERROR_CHARS = 500
MAX_TITLE_CHARS = 200

_SOURCE_SQL = """
SELECT s.id,
       s.notebook_id,
       s.kind,
       s.title,
       s.origin,
       s.status,
       s.error,
       COALESCE((s.metadata->>'chunk_count')::int, 0) AS chunk_count,
       s.created_at,
       s.updated_at
FROM sources s
WHERE s.id = %s
"""


class _IngestFailure(Exception):
    pass


def _clean_title(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned[:MAX_TITLE_CHARS] if cleaned else None


def _clean_origin(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _safe_error(message: str) -> str:
    cleaned = " ".join(str(message).split())
    if not cleaned:
        return "Source processing failed."
    return cleaned[:MAX_ERROR_CHARS].rstrip()


async def _insert_processing_source(
    conn: AsyncConnection,
    notebook_id: UUID,
    kind: str,
    title: str,
    origin: str | None,
    metadata: dict[str, object],
) -> UUID:
    async with conn.transaction():
        cursor = await conn.execute(
            """
            INSERT INTO sources (notebook_id, kind, title, origin, status, metadata)
            VALUES (%s, %s, %s, %s, 'processing', %s)
            RETURNING id
            """,
            (notebook_id, kind, title, origin, Jsonb(metadata)),
        )
        row = await cursor.fetchone()
    return row["id"]


async def _mark_failed(conn: AsyncConnection, source_id: UUID, message: str) -> None:
    async with conn.transaction():
        await conn.execute(
            "UPDATE sources SET status = 'failed', error = %s, updated_at = now() WHERE id = %s",
            (_safe_error(message), source_id),
        )


async def _fetch_source(conn: AsyncConnection, source_id: UUID) -> dict[str, object]:
    cursor = await conn.execute(_SOURCE_SQL, (source_id,))
    row = await cursor.fetchone()
    if row is None:  # pragma: no cover - the row was just inserted
        raise InputError("Source could not be loaded.")
    return source_dict(row)


async def _process_text(
    conn: AsyncConnection,
    source_id: UUID,
    notebook_id: UUID,
    text: str,
    provider: Provider,
    *,
    base_metadata: dict[str, object],
) -> None:
    try:
        drafts = chunk_document(text)
        if not drafts:
            raise _IngestFailure("Source did not contain any readable text.")
        result = await provider.embed([draft.text for draft in drafts])
        if len(result.vectors) != len(drafts):
            raise _IngestFailure("Embedding provider returned an unexpected number of vectors.")
        dimensions = result.dimensions
        if dimensions <= 0 or any(len(vector) != dimensions for vector in result.vectors):
            raise _IngestFailure("Embedding provider returned inconsistent dimensions.")
        model = result.model or provider.embedding_model
        metadata: dict[str, object] = {
            **base_metadata,
            "chunk_count": len(drafts),
            "char_count": len(text),
            "chunker": CHUNKER_VERSION,
            "embedding_model": model,
            "embedding_dimensions": dimensions,
        }
        async with conn.transaction():
            for draft, vector in zip(drafts, result.vectors, strict=True):
                cursor = await conn.execute(
                    """
                    INSERT INTO chunks (source_id, notebook_id, ordinal, text, heading)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (source_id, notebook_id, draft.ordinal, draft.text, draft.heading),
                )
                row = await cursor.fetchone()
                await conn.execute(
                    """
                    INSERT INTO chunk_embeddings (chunk_id, model, dimensions, embedding)
                    VALUES (%s, %s, %s, %s::vector)
                    """,
                    (row["id"], model, dimensions, vector_to_pg_literal(vector)),
                )
            await conn.execute(
                """
                UPDATE sources
                SET status = 'ready', error = NULL, metadata = %s, updated_at = now()
                WHERE id = %s
                """,
                (Jsonb(metadata), source_id),
            )
    except ProviderError as exc:
        await _mark_failed(conn, source_id, str(exc))
    except _IngestFailure as exc:
        await _mark_failed(conn, source_id, str(exc))
    except Exception:  # noqa: BLE001 - ingestion failures are recorded on the source
        logger.exception("Source processing failed", extra={"source_id": str(source_id)})
        await _mark_failed(conn, source_id, "Source processing failed.")


async def _create_text_source(
    conn: AsyncConnection,
    notebook_id: UUID,
    payload: SourceCreate,
    provider: Provider,
) -> dict[str, object]:
    raw = payload.content
    if raw is None or not raw.strip():
        raise InputError("Source content must not be empty.")
    if len(raw) > MAX_SOURCE_CHARS:
        raise PayloadTooLargeError("Source content exceeds the 1,000,000 character limit.")
    text = normalize_text(raw)
    if not text:
        raise InputError("Source content must not be empty.")
    kind_db = "md" if payload.kind == "markdown" else "txt"
    title = _clean_title(payload.title) or _clean_title(first_heading(text)) or "Untitled source"
    origin = _clean_origin(payload.origin)
    sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    base_metadata: dict[str, object] = {
        "format": "markdown" if kind_db == "md" else "text",
        "sha256": sha256,
    }
    source_id = await _insert_processing_source(
        conn, notebook_id, kind_db, title, origin, base_metadata
    )
    await _process_text(
        conn,
        source_id,
        notebook_id,
        text,
        provider,
        base_metadata=base_metadata,
    )
    return await _fetch_source(conn, source_id)


async def _create_url_source(
    conn: AsyncConnection,
    notebook_id: UUID,
    payload: SourceCreate,
    provider: Provider,
) -> dict[str, object]:
    raw_url = (payload.url or "").strip()
    if not raw_url:
        raise InputError("URL is required.")
    try:
        validated = await validate_public_url(raw_url)
    except UrlValidationError as exc:
        raise InputError(str(exc)) from exc
    explicit_title = _clean_title(payload.title)
    host = urlsplit(validated).hostname or "URL source"
    title = explicit_title or host[:MAX_TITLE_CHARS]
    source_id = await _insert_processing_source(conn, notebook_id, "url", title, validated, {})
    try:
        fetched = await fetch_url(validated)
    except (FetchError, UrlValidationError) as exc:
        await _mark_failed(conn, source_id, str(exc))
        return await _fetch_source(conn, source_id)
    except Exception:  # noqa: BLE001 - fetch failures are recorded on the source
        logger.exception("URL fetch failed", extra={"source_id": str(source_id)})
        await _mark_failed(conn, source_id, "URL fetch failed.")
        return await _fetch_source(conn, source_id)

    resolved_title = (
        explicit_title
        or _clean_title(fetched.title)
        or _clean_title(first_heading(fetched.text))
        or host[:MAX_TITLE_CHARS]
    )
    sha256 = hashlib.sha256(fetched.text.encode("utf-8")).hexdigest()
    async with conn.transaction():
        await conn.execute(
            "UPDATE sources SET title = %s, origin = %s, updated_at = now() WHERE id = %s",
            (resolved_title, fetched.final_url, source_id),
        )
    await _process_text(
        conn,
        source_id,
        notebook_id,
        fetched.text,
        provider,
        base_metadata={
            "format": fetched.format,
            "content_type": fetched.content_type,
            "final_url": fetched.final_url,
            "sha256": sha256,
        },
    )
    return await _fetch_source(conn, source_id)


async def create_source(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    payload: SourceCreate,
    provider: Provider,
) -> dict[str, object]:
    """Ingest one source into a notebook and return its source row."""
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    if payload.kind == "url":
        return await _create_url_source(conn, notebook_uuid, payload, provider)
    return await _create_text_source(conn, notebook_uuid, payload, provider)
