"""Hybrid retrieval over pgvector and Postgres full-text search with RRF.

``hybrid_rerank`` (M3 experiment E3) fuses the vector and lexical legs with the
same RRF as ``hybrid``, then deterministically reranks the fused pool with a
lexical-overlap bonus computed by :func:`rerank_by_lexical_overlap`. The helper
is pure and shared with ``evals.fast`` so the DB path and the offline eval path
produce identical rankings for identical candidates. Existing ``hybrid``,
``vector``, and ``lexical`` paths are unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from psycopg import AsyncConnection

RetrievalMode = Literal["hybrid", "vector", "lexical", "hybrid_rerank"]
VALID_MODES = frozenset({"hybrid", "vector", "lexical", "hybrid_rerank"})

#: Weight of the lexical-overlap feature added to the RRF score in
#: ``hybrid_rerank``. RRF contributions are 1 / (rrf_k + rank) ~= 0.016 at
#: rrf_k=60, so 0.02 lets a strong overlap bonus reorder near-ties without
#: drowning out the rank-based fusion.
RERANK_WEIGHT = 0.02

_OVERLAP_TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)*")
_OVERLAP_NUMERIC_COMMA_RE = re.compile(r"(?<=\d),(?=\d)")
_OVERLAP_STOPWORDS = frozenset(
    """
    a an the and or but of to in on at by for with from as is are was were be been being
    that this these those it its than then so such via per into about which who whom whose
    what when where why how do does did done have has had having will would can could should
    may might must i we you he she they them their his her our your my me us him also only
    just very more most some any all each both either neither there here
    """.split()
)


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
        return self.mode in {"hybrid", "vector", "hybrid_rerank"}

    @property
    def uses_lexical(self) -> bool:
        return self.mode in {"hybrid", "lexical", "hybrid_rerank"}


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


def _overlap_terms(text: str) -> list[str]:
    """Lowercase content terms; mirrors ``evals.scoring.tokenize`` for parity."""
    tokens: list[str] = []
    normalized = _OVERLAP_NUMERIC_COMMA_RE.sub(".", text.lower())
    for token in _OVERLAP_TOKEN_RE.findall(normalized):
        if token in _OVERLAP_STOPWORDS:
            continue
        if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
            token = token[:-1]
        if token:
            tokens.append(token)
    return tokens


def lexical_overlap(query: str, text: str) -> float:
    """Fraction of distinct query content terms present in ``text`` (0.0..1.0).

    Deterministic and dependency-free: the query and chunk text are tokenized
    into lowercase alphanumeric content terms (stopwords removed, light plural
    folding, decimal commas treated as dots), and the score is
    ``|terms(query) & terms(text)| / |terms(query)|``. An empty query or a chunk
    with no matching terms scores ``0.0``.
    """
    query_terms = set(_overlap_terms(query))
    if not query_terms:
        return 0.0
    chunk_terms = set(_overlap_terms(text))
    if not chunk_terms:
        return 0.0
    return len(query_terms & chunk_terms) / len(query_terms)


def rerank_by_lexical_overlap(
    query: str,
    candidates: Sequence[tuple[str, float, int | None, int | None]],
    texts: Mapping[str, str],
    *,
    limit: int,
    weight: float = RERANK_WEIGHT,
) -> list[tuple[str, float, int | None, int | None]]:
    """Deterministically rerank fused candidates with a lexical-overlap bonus.

    Formula: ``rerank_score = rrf_score + weight * lexical_overlap(query, text)``
    where ``lexical_overlap`` is :func:`lexical_overlap` (0.0..1.0). Higher
    scores rank first; ties break on chunk id. Candidates missing from ``texts``
    get an overlap of ``0.0``. Returns ``(chunk_id, rerank_score, vector_rank,
    lexical_rank)`` truncated to ``limit``.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    scored: list[tuple[str, float, int | None, int | None]] = []
    for chunk_id, rrf_score, vector_rank, lexical_rank in candidates:
        overlap = lexical_overlap(query, texts.get(chunk_id, ""))
        scored.append((chunk_id, float(rrf_score) + weight * overlap, vector_rank, lexical_rank))
    scored.sort(key=lambda row: (-row[1], row[0]))
    return scored[:limit]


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
    fuse_limit = config.evidence_k
    if config.mode == "hybrid_rerank":
        # Rerank a wider fused pool than the evidence window so the overlap
        # feature can promote candidates outside the plain RRF top-k.
        fuse_limit = max(config.evidence_k, config.vector_k, config.lexical_k)
    fused = fuse_rankings(
        [str(row["chunk_id"]) for row in vector_rows],
        [str(row["chunk_id"]) for row in lexical_rows],
        rrf_k=config.rrf_k,
        limit=fuse_limit,
    )
    if config.mode == "hybrid_rerank":
        texts = {chunk_id: str(details[chunk_id].get("text") or "") for chunk_id, *_ in fused}
        fused = rerank_by_lexical_overlap(query, fused, texts, limit=config.evidence_k)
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
