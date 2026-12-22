"""Read-only source tools: list_sources, search_sources, read_source."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.agent.contracts import (
    TOOL_CHUNK_TEXT_CHARS,
    ToolContext,
    ToolError,
    ToolOutcome,
    ToolSpec,
    evidence_ref_from_chunk,
    truncate_chunk_text,
)
from app.errors import InputError, NoSourcesError, ProviderFailure
from app.services import study

MAX_LIST_SOURCES = 50
DEFAULT_SEARCH_K = 6
MAX_SEARCH_K = 10
DEFAULT_READ_LIMIT = 4
MAX_READ_LIMIT = 8


class ListSourcesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchSourcesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(
        min_length=1,
        max_length=500,
        description="Natural-language search query about the notebook's sources.",
    )
    k: int = Field(default=DEFAULT_SEARCH_K, ge=1, le=MAX_SEARCH_K)


class ReadSourceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: UUID = Field(description="Id of a notebook source, as returned by list_sources.")
    after_ordinal: int = Field(default=0, ge=0)
    limit: int = Field(default=DEFAULT_READ_LIMIT, ge=1, le=MAX_READ_LIMIT)


async def _list_sources(ctx: ToolContext, _args: ListSourcesArgs) -> ToolOutcome:
    rows = await study.list_sources(ctx.conn, ctx.notebook_id)
    sources = [
        {
            "source_id": str(row.get("source_id") or row.get("id")),
            "title": row.get("title") or "",
            "kind": row.get("kind") or "unknown",
            "status": row.get("status") or "unknown",
            "chunk_count": int(row.get("chunk_count") or 0),
        }
        for row in list(rows)[:MAX_LIST_SOURCES]
    ]
    return ToolOutcome(result={"sources": sources})


async def _search_sources(ctx: ToolContext, args: SearchSourcesArgs) -> ToolOutcome:
    query = args.query.strip()
    if not query:
        raise ToolError("invalid_arguments", "query must not be blank.")
    try:
        rows = await study.search_sources(
            ctx.conn,
            ctx.notebook_id,
            query,
            provider=ctx.provider,
            settings=ctx.settings,
            k=args.k,
        )
    except NoSourcesError:
        return ToolOutcome(result={"results": []})
    except InputError as exc:
        raise ToolError("invalid_arguments", str(exc) or "Invalid search query.") from exc
    except ProviderFailure as exc:
        raise ToolError(
            "internal_error", str(exc) or "The embedding provider is unavailable."
        ) from exc
    results: list[dict[str, Any]] = []
    evidence = []
    for row in list(rows)[: args.k]:
        text = truncate_chunk_text(row.get("text") or "", TOOL_CHUNK_TEXT_CHARS)
        chunk_id = str(row.get("chunk_id"))
        source_id = str(row.get("source_id"))
        source_title = str(row.get("source_title") or "Untitled")
        heading = str(row.get("heading") or "")
        results.append(
            {
                "chunk_id": chunk_id,
                "source_id": source_id,
                "source_title": source_title,
                "heading": heading,
                "text": text,
                "score": float(row.get("score") or 0.0),
            }
        )
        evidence.append(
            evidence_ref_from_chunk(
                chunk_id=chunk_id,
                source_id=source_id,
                source_title=source_title,
                heading=heading,
                ordinal=row.get("ordinal"),
                text=text,
            )
        )
    return ToolOutcome(result={"results": results}, evidence=evidence)


async def _read_source(ctx: ToolContext, args: ReadSourceArgs) -> ToolOutcome:
    response = await study.read_source(
        ctx.conn,
        ctx.notebook_id,
        args.source_id,
        after_ordinal=args.after_ordinal,
        limit=args.limit,
    )
    source = response.get("source") if isinstance(response, dict) else None
    source = source if isinstance(source, dict) else {}
    source_id = str(source.get("source_id") or args.source_id)
    source_title = str(source.get("title") or "Untitled")
    items: list[dict[str, Any]] = []
    evidence = []
    for row in response.get("items") or []:
        if not isinstance(row, dict):
            continue
        text = truncate_chunk_text(row.get("text") or "", TOOL_CHUNK_TEXT_CHARS)
        chunk_id = str(row.get("chunk_id"))
        heading = str(row.get("heading") or "")
        try:
            ordinal = int(row.get("ordinal") or 0)
        except (TypeError, ValueError):
            ordinal = 0
        items.append({"chunk_id": chunk_id, "ordinal": ordinal, "heading": heading, "text": text})
        evidence.append(
            evidence_ref_from_chunk(
                chunk_id=chunk_id,
                source_id=source_id,
                source_title=source_title,
                heading=heading,
                ordinal=ordinal,
                text=text,
            )
        )
    next_ordinal = response.get("next_ordinal")
    if next_ordinal is not None:
        try:
            next_ordinal = int(next_ordinal)
        except (TypeError, ValueError):
            next_ordinal = None
    return ToolOutcome(
        result={
            "source_id": source_id,
            "items": items,
            "next_ordinal": next_ordinal,
        },
        evidence=evidence,
    )


SPECS: list[ToolSpec] = [
    ToolSpec(
        name="list_sources",
        description=(
            "List the notebook's sources with id, title, kind, ingestion status, and chunk "
            "count. Use it to discover source ids for read_source or to check what the "
            "notebook contains."
        ),
        arguments_model=ListSourcesArgs,
        handler=_list_sources,
    ),
    ToolSpec(
        name="search_sources",
        description=(
            "Hybrid semantic + lexical search over the notebook's ready chunks. Returns the "
            "best matching chunks (chunk_id, source_id, source_title, heading, text, score). "
            "Use it to gather evidence before answering; cite returned chunk_ids."
        ),
        arguments_model=SearchSourcesArgs,
        handler=_search_sources,
    ),
    ToolSpec(
        name="read_source",
        description=(
            "Read consecutive chunks of one source (by source_id) starting after a chunk "
            "ordinal. Returns chunk items plus next_ordinal for paging (null at the end)."
        ),
        arguments_model=ReadSourceArgs,
        handler=_read_source,
    ),
]
