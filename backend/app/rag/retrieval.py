"""Hybrid retrieval over pgvector and Postgres full-text search with RRF."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from psycopg import AsyncConnection

RetrievalMode = Literal["hybrid", "vector", "lexical"]
VALID_MODES = frozenset({"hybrid", "vector", "lexical"})


@dataclass(frozen=True, slots=True)
class RetrievalConfig:
    mode: RetrievalMode = "hybrid"
    vector_k: int = 10
    lexical_k: int = 10
    rrf_k: int = 60
    evidence_k: int = 6

    def validate(self) -> RetrievalConfig:
        if self.mode not in VALID_MODES:
            raise ValueError(f"Unsupported retrieval mode: {self.mode!r}")
        for name, value, upper in (
            ("vector_k", self.vector_k, 50),
            ("lexical_k", self.lexical_k, 50),
            ("rrf_k", self.rrf_k, 1000),
            ("evidence_k", self.evidence_k, 20),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > upper:
                raise ValueError(f"{name} must be an integer between 1 and {upper}.")
        return self

    def as_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "vector_k": self.vector_k,
            "lexical_k": self.lexical_k,
            "rrf_k": self.rrf_k,
            "evidence_k": self.evidence_k,
        }

    @property
    def uses_vector(self) -> bool:
        return self.mode in {"hybrid", "vector"}

    @property
    def uses_lexical(self) -> bool:
        return self.mode in {"hybrid", "lexical"}


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: str
    source_id: str
    source_title: str
    heading: str | None
    ordinal: int
    text: str
    score: float
    vector_rank: int | None
    lexical_rank: int | None


def vector_to_pg_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(value):.9g}" for value in vector) + "]"


def fuse_rankings(
    vector_ids: Sequence[str],
    lexical_ids: Sequence[str],
    *,
    rrf_k: int = 60,
    limit: int,
) -> list[tuple[str, float, int | None, int | None]]:
    """Fuse ranked id lists with reciprocal rank fusion.

    Each leg contributes 1 / (rrf_k + rank). Ties break on chunk id so the
    result is deterministic. Returns (chunk_id, score, vector_rank, lexical_rank).
    """
    scores: dict[str, float] = {}
    vector_ranks: dict[str, int] = {}
    lexical_ranks: dict[str, int] = {}
    for rank, chunk_id in enumerate(vector_ids, 1):
        if chunk_id in vector_ranks:
            continue
        vector_ranks[chunk_id] = rank
        scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (rrf_k + rank)
    for rank, chunk_id in enumerate(lexical_ids, 1):
        if chunk_id in lexical_ranks:
            continue
        lexical_ranks[chunk_id] = rank
        scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (rrf_k + rank)
    ordered = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))
    return [
        (chunk_id, scores[chunk_id], vector_ranks.get(chunk_id), lexical_ranks.get(chunk_id))
        for chunk_id in ordered[:limit]
    ]


_VECTOR_SQL = """
SELECT c.id AS chunk_id,
       c.source_id AS source_id,
       s.title AS source_title,
       c.heading AS heading,
       c.ordinal AS ordinal,
       c.text AS text,
       1 - (e.embedding <=> %s::vector) AS rank_score
FROM chunks c
JOIN sources s ON s.id = c.source_id
JOIN chunk_embeddings e ON e.chunk_id = c.id
WHERE c.notebook_id = %s
  AND s.status = 'ready'
  AND e.model = %s
  AND e.dimensions = %s
ORDER BY e.embedding <=> %s::vector ASC, c.id ASC
LIMIT %s
"""

_LEXICAL_SQL = """
SELECT c.id AS chunk_id,
       c.source_id AS source_id,
       s.title AS source_title,
       c.heading AS heading,
       c.ordinal AS ordinal,
       c.text AS text,
       ts_rank_cd(c.tsv, plainto_tsquery('simple', %s)) AS rank_score
FROM chunks c
JOIN sources s ON s.id = c.source_id
WHERE c.notebook_id = %s
  AND s.status = 'ready'
  AND c.tsv @@ plainto_tsquery('simple', %s)
ORDER BY rank_score DESC, c.id ASC
LIMIT %s
"""


async def retrieve_chunks(
    conn: AsyncConnection,
    notebook_id: str,
    query: str,
    query_vector: Sequence[float],
    *,
    config: RetrievalConfig,
    embedding_model: str,
    dimensions: int,
) -> list[RetrievedChunk]:
    """Run the configured retrieval legs and return fused, ranked chunks."""
    config.validate()
    vector_rows: list[dict[str, object]] = []
    lexical_rows: list[dict[str, object]] = []
    if config.uses_vector:
        cursor = await conn.execute(
            _VECTOR_SQL,
            (
                vector_to_pg_literal(query_vector),
                notebook_id,
                embedding_model,
                dimensions,
                vector_to_pg_literal(query_vector),
                config.vector_k,
            ),
        )
        vector_rows = list(await cursor.fetchall())
    if config.uses_lexical:
        cursor = await conn.execute(
            _LEXICAL_SQL,
            (query, notebook_id, query, config.lexical_k),
        )
        lexical_rows = list(await cursor.fetchall())

    details: dict[str, dict[str, object]] = {}
    for row in (*vector_rows, *lexical_rows):
        details[str(row["chunk_id"])] = row
    fused = fuse_rankings(
        [str(row["chunk_id"]) for row in vector_rows],
        [str(row["chunk_id"]) for row in lexical_rows],
        rrf_k=config.rrf_k,
        limit=config.evidence_k,
    )
    results: list[RetrievedChunk] = []
    for chunk_id, score, vector_rank, lexical_rank in fused:
        row = details[chunk_id]
        heading = row.get("heading")
        results.append(
            RetrievedChunk(
                chunk_id=chunk_id,
                source_id=str(row["source_id"]),
                source_title=str(row["source_title"]),
                heading=str(heading) if heading is not None else None,
                ordinal=int(row["ordinal"]),  # type: ignore[arg-type]
                text=str(row["text"]),
                score=score,
                vector_rank=vector_rank,
                lexical_rank=lexical_rank,
            )
        )
    return results
