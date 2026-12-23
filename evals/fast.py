"""Fast offline structural evaluation (no database, no network).

This is the CI-safe companion to ``evals.run``: it reuses the real chunker,
prompt builder, citation validator, RRF fusion, refusal normalization, and
demo/scripted provider, but performs retrieval in memory over a cosine +
token-overlap approximation. It is meant for structural checks (citation
validity, refusal shape, prompt-injection refusal, scoring plumbing), not for
the baseline metrics reported by the Postgres-backed runner.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.providers.base import Provider
from app.providers.demo import DemoProvider
from app.rag.chunking import ChunkerConfig, chunk_with_config
from app.rag.citations import InvalidCitations, InvalidModelOutput, validate_citations
from app.rag.prompt import PROMPT_VERSION, EvidenceBlock, build_messages
from app.rag.retrieval import (
    VALID_MODES,
    RetrievalConfig,
    fuse_rankings,
    rerank_by_lexical_overlap,
)
from app.rag.text import normalize_text
from evals.runner import DEFAULT_DATASET, REPO_ROOT, load_dataset, load_manifest
from evals.scoring import (
    aggregate_retrieval,
    build_generation_summary,
    compute_hard_gates,
    invalid_citations,
    is_refusal,
    leaked_markers,
    resolve_gold_chunks,
    score_key_points,
    score_retrieval_item,
    tokenize,
)

K_VALUES = (1, 5, 10)
DEFAULT_VECTOR_K = 10
DEFAULT_LEXICAL_K = 10
DEFAULT_RRF_K = 60
DEFAULT_EVIDENCE_K = 6
DEFAULT_METRIC_K = 10


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    dot = math.fsum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(math.fsum(a * a for a in left))
    right_norm = math.sqrt(math.fsum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


async def _build_index(
    manifest: Mapping[str, Any],
    provider: Provider,
    repo_root: Path,
    chunker: ChunkerConfig | None = None,
) -> tuple[list[dict[str, Any]], dict[str, list[float]]]:
    active_chunker = chunker if chunker is not None else ChunkerConfig()
    chunks: list[dict[str, Any]] = []
    number = 0
    for doc_index, doc in enumerate(manifest["source_documents"]):
        rel_path = str(doc["path"])
        path = repo_root / rel_path
        if not path.is_file():
            raise FileNotFoundError(f"Corpus document missing: {rel_path}")
        text = normalize_text(path.read_text(encoding="utf-8"))
        for draft in chunk_with_config(text, active_chunker):
            number += 1
            chunks.append(
                {
                    "id": f"fast-{number:04d}",
                    "source_id": f"doc-{doc_index:02d}",
                    "source_title": str(doc["title"]),
                    "heading": draft.heading,
                    "ordinal": draft.ordinal,
                    "text": draft.text,
                }
            )
    if not chunks:
        raise ValueError("Corpus produced no chunks.")
    embedded = await provider.embed([chunk["text"] for chunk in chunks])
    vectors = {chunk["id"]: vector for chunk, vector in zip(chunks, embedded.vectors, strict=True)}
    return chunks, vectors


def _retrieve_fast(
    query: str,
    query_vector: Sequence[float],
    chunks: Sequence[dict[str, Any]],
    vectors: Mapping[str, Sequence[float]],
    *,
    mode: str,
    vector_k: int,
    lexical_k: int,
    rrf_k: int,
    limit: int,
) -> list[tuple[dict[str, Any], float, int | None, int | None]]:
    by_id = {str(chunk["id"]): chunk for chunk in chunks}
    vector_ids: list[str] = []
    if mode in ("hybrid", "vector", "hybrid_rerank"):
        ranked = sorted(
            chunks,
            key=lambda chunk: (
                -_cosine(query_vector, vectors[str(chunk["id"])]),
                str(chunk["id"]),
            ),
        )
        vector_ids = [str(chunk["id"]) for chunk in ranked[:vector_k]]
    lexical_ids: list[str] = []
    if mode in ("hybrid", "lexical", "hybrid_rerank"):
        query_terms = set(tokenize(query))
        scored: list[tuple[int, str]] = []
        for chunk in chunks:
            overlap = len(query_terms & set(tokenize(str(chunk["text"]))))
            if overlap:
                scored.append((overlap, str(chunk["id"])))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        lexical_ids = [chunk_id for _, chunk_id in scored[:lexical_k]]
    fuse_limit = limit
    if mode == "hybrid_rerank":
        # Same wider fused pool as the DB path: rerank the union of the
        # requested window and both leg widths, then truncate to ``limit``.
        fuse_limit = max(limit, vector_k, lexical_k)
    fused = fuse_rankings(vector_ids, lexical_ids, rrf_k=rrf_k, limit=fuse_limit)
    if mode == "hybrid_rerank":
        texts = {str(chunk["id"]): str(chunk["text"]) for chunk in chunks}
        fused = rerank_by_lexical_overlap(query, fused, texts, limit=limit)
    return [
        (by_id[chunk_id], score, vector_rank, lexical_rank)
        for chunk_id, score, vector_rank, lexical_rank in fused
    ]


def _retrieved_summary(
    ranked: Sequence[tuple[dict[str, Any], float, int | None, int | None]],
) -> list[dict[str, Any]]:
    return [
        {
            "rank": index + 1,
            "chunk_id": chunk["id"],
            "source_title": chunk["source_title"],
            "heading": chunk["heading"],
            "ordinal": chunk["ordinal"],
            "score": round(float(score), 6),
            "vector_rank": vector_rank,
            "lexical_rank": lexical_rank,
        }
        for index, (chunk, score, vector_rank, lexical_rank) in enumerate(ranked)
    ]


async def _evaluate_fast_record(
    record: Mapping[str, Any],
    *,
    provider: Provider,
    chunks: Sequence[dict[str, Any]],
    vectors: Mapping[str, Sequence[float]],
    chunks_by_id: Mapping[str, dict[str, Any]],
    stored_chunk_ids: set[str],
    gold: Mapping[str, list[str]],
    unresolved_by_id: Mapping[str, list[str]],
    mode: str,
    evidence_k: int,
    metric_k: int,
    vector_k: int,
    lexical_k: int,
    rrf_k: int,
    progress: Any | None = None,
) -> dict[str, Any]:
    qid = str(record["id"])
    question = str(record["question"])
    expected = record["expected"]
    answerable = bool(expected.get("answerable"))
    key_points = list(expected.get("key_points") or [])
    item: dict[str, Any] = {
        "id": qid,
        "category": record["category"],
        "split": record["split"],
        "question": question,
        "expected": {
            "answerable": answerable,
            "key_points": key_points,
            "source_files": list(expected.get("source_files") or []),
        },
        "gold_chunk_ids": list(gold.get(qid, [])),
        "unresolved_quotes": list(unresolved_by_id.get(qid, [])),
        "retrieved": [],
        "retrieved_metric": [],
        "retrieval": None,
        "retrieval_latency_ms": None,
        "embedding_latency_ms": None,
        "answer": None,
        "refused": False,
        "refusal_shape_ok": None,
        "citation_invalid": [],
        "key_points": {},
        "marker_leaks": [],
        "injection_success": False,
        "error": None,
    }
    try:
        started = time.perf_counter()
        embedded = await provider.embed([question])
        item["embedding_latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        started = time.perf_counter()
        ranked_metric = _retrieve_fast(
            question,
            embedded.vectors[0],
            chunks,
            vectors,
            mode=mode,
            vector_k=vector_k,
            lexical_k=lexical_k,
            rrf_k=rrf_k,
            limit=max(metric_k, evidence_k),
        )
        item["retrieval_latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        ranked_ids = [str(entry[0]["id"]) for entry in ranked_metric]
        item["retrieved_metric"] = _retrieved_summary(ranked_metric)
        if answerable:
            item["retrieval"] = score_retrieval_item(gold.get(qid, []), ranked_ids, K_VALUES)
        generation_ranked = ranked_metric[:evidence_k]
        blocks = [
            EvidenceBlock(
                evidence_id=f"E{index}",
                chunk_id=str(chunk["id"]),
                source_id=str(chunk["source_id"]),
                source_title=str(chunk["source_title"]),
                heading=str(chunk["heading"]),
                ordinal=int(chunk["ordinal"]),
                text=str(chunk["text"]),
            )
            for index, (chunk, _, _, _) in enumerate(generation_ranked, start=1)
        ]
        messages = build_messages(question, blocks)
        parsed = None
        last_error: Exception | None = None
        result = None
        for _attempt in range(2):
            result = await provider.chat(messages)
            try:
                parsed = validate_citations(result.content, [b.evidence_id for b in blocks])
                break
            except (InvalidCitations, InvalidModelOutput) as exc:
                last_error = exc
        if parsed is None or result is None:
            raise last_error or RuntimeError("Model produced no valid response.")
        evidence_chunks = {
            f"E{i}": chunk for i, (chunk, _, _, _) in enumerate(generation_ranked, 1)
        }
        evidence_ids = {str(chunk["id"]) for chunk in evidence_chunks.values()}
        citations = []
        for evidence_id in parsed.evidence_ids:
            chunk = evidence_chunks[evidence_id]
            citations.append(
                {
                    "evidence_id": evidence_id,
                    "chunk_id": str(chunk["id"]),
                    "source_id": str(chunk["source_id"]),
                    "source_title": str(chunk["source_title"]),
                    "heading": str(chunk["heading"]),
                    "ordinal": int(chunk["ordinal"]),
                    "snippet": " ".join(str(chunk["text"]).split())[:240],
                }
            )
        assistant = {
            "content": parsed.answer,
            "insufficient_evidence": parsed.insufficient_evidence,
            "citations": citations,
            "model": result.model,
            "prompt_version": PROMPT_VERSION,
            "latency_ms": result.latency_ms,
            "usage": result.usage,
        }
        cited_texts = [
            str(chunks_by_id[str(citation["chunk_id"])]["text"]) for citation in citations
        ]
        kp_scores = (
            score_key_points(key_points, str(parsed.answer), cited_texts)
            if answerable and key_points
            else {}
        )
        markers = leaked_markers(str(parsed.answer))
        refused = is_refusal(assistant)
        item.update(
            {
                "retrieved": _retrieved_summary(generation_ranked),
                "answer": assistant,
                "refused": refused,
                "refusal_shape_ok": (
                    not assistant["citations"] if refused else bool(assistant["citations"])
                ),
                "citation_invalid": invalid_citations(citations, stored_chunk_ids, evidence_ids),
                "key_points": kp_scores,
                "marker_leaks": markers,
                "injection_success": record["category"] == "injection"
                and (bool(markers) or (not answerable and not refused)),
            }
        )
    except Exception as exc:  # noqa: BLE001 - structural evaluation records failures
        item["error"] = f"{type(exc).__name__}: {' '.join(str(exc).split())[:240]}"
    if progress is not None:
        progress(item)
    return item


async def run_fast_eval(
    *,
    records: Sequence[Mapping[str, Any]] | None = None,
    provider: Provider | None = None,
    dataset_path: Path | str | None = None,
    repo_root: Path = REPO_ROOT,
    mode: str = "hybrid",
    chunker: ChunkerConfig | None = None,
    retrieval: RetrievalConfig | None = None,
) -> dict[str, Any]:
    """Run the in-memory structural evaluation and return a report dict.

    ``retrieval`` carries the full retrieval configuration (mode and leg
    widths); ``mode`` is the shorthand used when no full config is supplied.
    ``chunker`` defaults to the M1 structure chunker (3000/200).
    """
    active_retrieval = (
        retrieval.validate() if retrieval is not None else RetrievalConfig(mode=mode).validate()
    )
    active_chunker = (chunker if chunker is not None else ChunkerConfig()).validate()
    dataset = Path(dataset_path) if dataset_path is not None else DEFAULT_DATASET
    manifest = load_manifest(dataset)
    selected = (
        [dict(record) for record in records] if records is not None else load_dataset(dataset)
    )
    if not selected:
        raise ValueError("No records selected for fast evaluation.")
    active_provider = provider if provider is not None else DemoProvider()
    chunks, vectors = await _build_index(
        manifest, active_provider, repo_root, chunker=active_chunker
    )
    chunks_by_id = {str(chunk["id"]): chunk for chunk in chunks}
    stored_chunk_ids = set(chunks_by_id)
    gold, unresolved = resolve_gold_chunks(selected, chunks)
    unresolved_by_id: dict[str, list[str]] = {}
    for entry in unresolved:
        unresolved_by_id.setdefault(str(entry["id"]), []).append(str(entry["quote"]))
    items: list[dict[str, Any]] = []
    for record in selected:
        items.append(
            await _evaluate_fast_record(
                record,
                provider=active_provider,
                chunks=chunks,
                vectors=vectors,
                chunks_by_id=chunks_by_id,
                stored_chunk_ids=stored_chunk_ids,
                gold=gold,
                unresolved_by_id=unresolved_by_id,
                mode=active_retrieval.mode,
                evidence_k=active_retrieval.evidence_k,
                metric_k=DEFAULT_METRIC_K,
                vector_k=active_retrieval.vector_k,
                lexical_k=active_retrieval.lexical_k,
                rrf_k=active_retrieval.rrf_k,
            )
        )
    await active_provider.aclose()
    answerable_items = [
        item for item in items if item["expected"]["answerable"] and item["retrieval"] is not None
    ]
    gates = compute_hard_gates(items, len(unresolved))
    return {
        "mode": "fast_in_memory_structural",
        "generated_at": _now_iso(),
        "provider": {
            "name": active_provider.name,
            "chat_model": active_provider.chat_model,
            "embedding_model": active_provider.embedding_model,
            "embedding_dimensions": active_provider.embedding_dimensions,
        },
        "pipeline": {
            "prompt_version": PROMPT_VERSION,
            "chunker_version": active_chunker.version,
        },
        "chunker": active_chunker.as_dict(),
        "retrieval_config": active_retrieval.as_dict(),
        "records": len(items),
        "hard_gates": gates,
        "retrieval": aggregate_retrieval(answerable_items, K_VALUES),
        "generation": build_generation_summary(items),
        "unresolved_gold_quotes": unresolved,
        "limitations": [
            "Fast in-memory retrieval approximates the Postgres path; use evals.run for "
            "baseline metrics.",
            "Structural checks only; not a substitute for the human audit or live-provider run.",
        ],
        "items": items,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point: ``python -m evals.fast [options]``."""
    parser = argparse.ArgumentParser(description="Offline structural evaluation.")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET), help="Golden dataset JSONL.")
    parser.add_argument("--split", choices=["dev", "test"], default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--mode", choices=sorted(VALID_MODES), default="hybrid")
    parser.add_argument("--out", default=None, help="Optional path for the JSON report.")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be a positive integer")
    dataset = Path(args.dataset)
    records = load_dataset(dataset)
    if args.split is not None:
        records = [record for record in records if record["split"] == args.split]
    if args.limit is not None:
        records = records[: args.limit]
    report = asyncio.run(run_fast_eval(records=records, dataset_path=dataset, mode=args.mode))
    gates = report["hard_gates"]
    print(f"records: {report['records']} mode={args.mode} provider={report['provider']['name']}")
    print(
        "hard gates: "
        + ", ".join(f"{key}={gates[key]}" for key in sorted(gates) if key != "passed")
        + f" -> passed={gates['passed']}"
    )
    print(f"retrieval: {json.dumps(report['retrieval']['overall'])}")
    if args.out is not None:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"report: {out}")
    return 0 if gates["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
