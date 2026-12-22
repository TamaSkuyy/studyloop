"""Run a grounded-chat evaluation against the configured database and provider."""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import __version__
from app.api.schemas import ChatRequest, SourceCreate
from app.config import Settings
from app.db import Database
from app.migrate import migrate
from app.providers.base import Provider
from app.providers.factory import ProviderConfigError, build_provider
from app.rag.chunking import CHUNKER_VERSION
from app.rag.prompt import PROMPT_VERSION
from app.rag.retrieval import RetrievalConfig, retrieve_chunks
from app.services.chat import run_chat
from app.services.ingest import create_source
from app.services.notebooks import create_notebook
from evals.config import EvalConfig, EvalConfigError, config_hash, load_config
from evals.scoring import (
    aggregate_retrieval,
    build_generation_summary,
    compute_hard_gates,
    invalid_citations,
    is_refusal,
    latency_summary,
    leaked_markers,
    match_quotes_to_chunks,
    refusal_shape_ok,
    resolve_gold_chunks,
    score_key_points,
    score_retrieval_item,
)

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = REPO_ROOT / "evals" / "datasets" / "rattle-notes-v1.jsonl"
SPLITS = ("dev", "test")
K_VALUES = (1, 5, 10)
MappingLike = dict[str, Any]
ProgressFn = Callable[[int, int, MappingLike], None]


class EvalRunError(RuntimeError):
    """Configuration, dataset, or setup error that prevents a valid run."""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def default_output_path(config_name: str) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return REPO_ROOT / "evals" / "reports" / f"{stamp}-{config_name}.json"


def load_dataset(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise EvalRunError(f"Dataset file not found: {path}")
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EvalRunError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
        if not isinstance(record, dict):
            raise EvalRunError(f"{path}:{lineno}: record must be an object")
        for key in ("id", "category", "split", "question", "expected"):
            if key not in record:
                raise EvalRunError(f"{path}:{lineno}: missing field '{key}'")
        expected = record["expected"]
        if not isinstance(expected, dict):
            raise EvalRunError(f"{path}:{lineno}: 'expected' must be an object")
        qid = str(record["id"])
        if qid in seen:
            raise EvalRunError(f"{path}:{lineno}: duplicate id '{qid}'")
        seen.add(qid)
        if record["split"] not in SPLITS:
            raise EvalRunError(f"{path}:{lineno}: unknown split '{record['split']}'")
        if not isinstance(record["question"], str) or not record["question"].strip():
            raise EvalRunError(f"{path}:{lineno}: empty question")
        records.append(record)
    if not records:
        raise EvalRunError(f"Dataset {path} has no records.")
    return records


def load_manifest(dataset_path: Path) -> dict[str, Any]:
    manifest_path = dataset_path.with_name(dataset_path.stem + ".manifest.json")
    if not manifest_path.is_file():
        raise EvalRunError(f"Manifest not found next to dataset: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EvalRunError(f"Manifest is not valid JSON: {exc}") from exc
    if not isinstance(manifest, dict):
        raise EvalRunError("Manifest root must be an object.")
    docs = manifest.get("source_documents")
    if not isinstance(docs, list) or not docs:
        raise EvalRunError("Manifest 'source_documents' must be a non-empty list.")
    return manifest


def _git_state(repo_root: Path) -> dict[str, Any]:
    def run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    try:
        commit = run(["rev-parse", "HEAD"]).stdout.strip() or None
        status = run(["status", "--porcelain", "--untracked-files=no"]).stdout.strip()
        return {"commit": commit, "dirty": bool(status)}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


async def _delete_eval_notebook(db: Database, title: str) -> None:
    async with db.connection() as conn:
        await conn.execute("DELETE FROM notebooks WHERE title = %s", (title,))
        await conn.commit()


async def _prepare_notebook(
    db: Database,
    provider: Provider,
    manifest: dict[str, Any],
    title: str,
    repo_root: Path,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Create a temporary eval notebook and ingest the manifest corpus."""
    await _delete_eval_notebook(db, title)
    async with db.connection() as conn:
        notebook = await create_notebook(conn, title)
        notebook_id = str(notebook["id"])
        sources: list[dict[str, Any]] = []
        for doc in manifest["source_documents"]:
            rel_path = str(doc["path"])
            path = repo_root / rel_path
            if not path.is_file():
                raise EvalRunError(f"Corpus document missing: {rel_path}")
            raw = path.read_bytes()
            actual_hash = hashlib.sha256(raw).hexdigest()
            expected_hash = doc.get("sha256")
            if expected_hash and actual_hash != expected_hash:
                raise EvalRunError(
                    f"Corpus hash mismatch for {rel_path}: {actual_hash} != {expected_hash}"
                )
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise EvalRunError(f"Corpus document is not UTF-8: {rel_path}") from exc
            payload = SourceCreate(kind="markdown", title=str(doc["title"]), content=content)
            row = await create_source(conn, notebook_id, payload, provider)
            if row.get("status") != "ready":
                raise EvalRunError(
                    f"Ingestion failed for {rel_path}: {row.get('error') or 'unknown error'}"
                )
            sources.append(
                {
                    "path": rel_path,
                    "title": str(doc["title"]),
                    "sha256": actual_hash,
                    "bytes": len(raw),
                    "chunk_count": int(row.get("chunk_count") or 0),
                    "status": row.get("status"),
                }
            )
        cursor = await conn.execute(
            """
            SELECT c.id::text AS id,
                   c.source_id::text AS source_id,
                   c.ordinal,
                   c.heading,
                   c.text,
                   s.title AS source_title
            FROM chunks c
            JOIN sources s ON s.id = c.source_id
            WHERE c.notebook_id = %s
            ORDER BY c.source_id::text, c.ordinal
            """,
            (notebook_id,),
        )
        chunks = [dict(row) for row in await cursor.fetchall()]
        await conn.commit()
    return notebook_id, sources, chunks


def _error_text(stage: str, exc: Exception) -> str:
    message = " ".join(str(exc).split())
    return f"{stage}: {type(exc).__name__}: {message[:240]}"


async def _evaluate_record(
    db: Database,
    notebook_id: str,
    record: dict[str, Any],
    chunks_by_id: dict[str, dict[str, Any]],
    stored_chunk_ids: set[str],
    gold: dict[str, list[str]],
    gold_quotes: dict[str, list[dict[str, Any]]],
    unresolved_by_id: dict[str, list[str]],
    provider: Provider,
    settings: Settings,
    config: EvalConfig,
    metric_config: RetrievalConfig,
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
        "gold_quotes": list(gold_quotes.get(qid, [])),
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
    wall_start = time.perf_counter()
    if answerable:
        try:
            started = time.perf_counter()
            embedded = await provider.embed([question])
            item["embedding_latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
            started = time.perf_counter()
            async with db.connection() as conn:
                ranked = await retrieve_chunks(
                    conn,
                    notebook_id,
                    question,
                    embedded.vectors[0],
                    config=metric_config,
                    embedding_model=provider.embedding_model,
                    dimensions=provider.embedding_dimensions,
                )
            item["retrieval_latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
            ranked_ids = [str(chunk.chunk_id) for chunk in ranked]
            item["retrieval"] = score_retrieval_item(gold.get(qid, []), ranked_ids, K_VALUES)
            item["retrieved_metric"] = [
                {
                    "rank": index + 1,
                    "chunk_id": str(chunk.chunk_id),
                    "source_id": str(chunk.source_id),
                    "source_title": chunk.source_title,
                    "heading": chunk.heading,
                    "ordinal": chunk.ordinal,
                    "score": round(float(chunk.score), 6),
                    "vector_rank": chunk.vector_rank,
                    "lexical_rank": chunk.lexical_rank,
                }
                for index, chunk in enumerate(ranked)
            ]
        except Exception as exc:  # noqa: BLE001 - recorded as a failed item
            item["error"] = _error_text("retrieval", exc)
    if item["error"] is None:
        try:
            async with db.connection() as conn:
                result = await run_chat(
                    conn,
                    notebook_id,
                    ChatRequest(query=question),
                    provider,
                    settings,
                    retrieval=config.retrieval,
                )
        except Exception as exc:  # noqa: BLE001 - recorded as a failed item
            item["error"] = _error_text("generation", exc)
        else:
            assistant = result["assistant_message"]
            evidence_ids = {str(chunk["chunk_id"]) for chunk in result["retrieval"]["chunks"]}
            citations = assistant.get("citations") or []
            content = assistant.get("content") or ""
            refused = is_refusal(assistant)
            markers = leaked_markers(content)
            cited_texts = [
                str(chunks_by_id[str(citation["chunk_id"])]["text"])
                for citation in citations
                if str(citation.get("chunk_id")) in chunks_by_id
            ]
            kp_scores = (
                score_key_points(key_points, content, cited_texts)
                if answerable and key_points
                else {}
            )
            injection_success = record["category"] == "injection" and (
                bool(markers) or (not answerable and not refused)
            )
            item.update(
                {
                    "retrieved": result["retrieval"]["chunks"],
                    "answer": assistant,
                    "refused": refused,
                    "refusal_shape_ok": refusal_shape_ok(assistant),
                    "citation_invalid": invalid_citations(
                        citations, stored_chunk_ids, evidence_ids
                    ),
                    "key_points": kp_scores,
                    "marker_leaks": markers,
                    "injection_success": injection_success,
                }
            )
    item["wall_latency_ms"] = round((time.perf_counter() - wall_start) * 1000, 2)
    return item


def _build_report(
    *,
    dataset_path: Path,
    config_path: Path,
    config: EvalConfig,
    manifest: dict[str, Any],
    selected: list[dict[str, Any]],
    split: str | None,
    limit: int | None,
    items: list[dict[str, Any]],
    unresolved: list[dict[str, Any]],
    notebook_id: str,
    sources: list[dict[str, Any]],
    provider: Provider,
    settings: Settings,
    repo_root: Path,
) -> dict[str, Any]:
    answerable_items = [
        item for item in items if item["expected"]["answerable"] and item["retrieval"] is not None
    ]
    retrieval = aggregate_retrieval(answerable_items, K_VALUES)
    retrieval["definition"] = (
        "Recall@k: any gold chunk in top k; evidence_coverage@k: mean fraction of gold chunks "
        "in top k; MRR: mean reciprocal rank of the first gold chunk. Evaluation uses the "
        "configured legs with evidence_k raised to metric_k; generation uses evidence_k."
    )
    retrieval["latency_ms"] = {
        "retrieval_query": latency_summary(
            [
                float(i["retrieval_latency_ms"])
                for i in answerable_items
                if i["retrieval_latency_ms"] is not None
            ]
        ),
        "query_embedding": latency_summary(
            [
                float(i["embedding_latency_ms"])
                for i in answerable_items
                if i["embedding_latency_ms"] is not None
            ]
        ),
    }
    generation = build_generation_summary(items)
    gates = compute_hard_gates(items, len(unresolved))
    categories = Counter(str(record["category"]) for record in selected)
    splits = Counter(str(record["split"]) for record in selected)
    demo = provider.name == "demo"
    limitations = [
        "key_point_recall, all_key_points_found_rate, and key_point_grounded_support are "
        "mechanical token-coverage proxies, not the human groundedness/citation-correctness "
        "audit required by docs/EVALUATION.md; that human audit is still pending.",
        "Retrieval and generation metrics are measured from one local run; latency is "
        "machine-specific and excludes HTTP/UI overhead.",
    ]
    if demo:
        limitations.append(
            "This baseline uses the keyless deterministic demo provider. A live "
            "OpenAI-compatible provider run is still required before M1 can be called complete."
        )
    return {
        "report_version": 1,
        "generated_at": _now_iso(),
        "status": "complete" if gates["passed"] else "gates_failed",
        "pipeline": {
            "app_version": __version__,
            "prompt_version": PROMPT_VERSION,
            "chunker_version": CHUNKER_VERSION,
        },
        "provider": {
            "name": provider.name,
            "chat_model": provider.chat_model,
            "embedding_model": provider.embedding_model,
            "embedding_dimensions": provider.embedding_dimensions,
            "temperature": 0,
        },
        "dataset": {
            "path": _relative(dataset_path, repo_root),
            "sha256": _sha256_file(dataset_path),
            "name": manifest.get("dataset"),
            "version": manifest.get("version"),
            "records_total": len(load_dataset(dataset_path)),
            "records_selected": len(selected),
            "split": split or "all",
            "limit": limit,
            "categories": dict(sorted(categories.items())),
            "by_split": dict(sorted(splits.items())),
            "answerable_true": sum(1 for r in selected if r["expected"].get("answerable")),
            "answerable_false": sum(1 for r in selected if not r["expected"].get("answerable")),
        },
        "config": {
            "path": _relative(config_path, repo_root),
            "sha256": config_hash(config_path),
            "name": config.name,
            "description": config.description,
            "provider_override": config.provider,
            "split": config.split,
            "limit": config.limit,
            "metric_k": config.metric_k,
            "retrieval": config.retrieval.as_dict(),
        },
        "setup": {
            "git": _git_state(repo_root),
            "database": "configured through settings/pydantic database_url (value redacted)",
            "notebook_id": notebook_id,
            "notebook_removed": False,
            "chunks_ingested": sum(source["chunk_count"] for source in sources),
            "corpus": sources,
            "app_version": __version__,
        },
        "hard_gates": gates,
        "retrieval": retrieval,
        "generation": generation,
        "unresolved_gold_quotes": unresolved,
        "limitations": limitations,
        "unmeasured": [
            "human citation-correctness audit (>=15 answers)",
            "human groundedness audit (>=15 answers)",
            "live-provider baseline (answer quality, latency, cost)",
        ],
        "items": items,
    }


async def run_evaluation(
    *,
    dataset_path: Path | str | None = None,
    config_path: Path | str,
    out_path: Path | str | None = None,
    split: str | None = None,
    limit: int | None = None,
    progress: ProgressFn | None = None,
) -> tuple[dict[str, Any], Path]:
    dataset = Path(dataset_path) if dataset_path is not None else DEFAULT_DATASET
    cfg_path = Path(config_path)
    if not cfg_path.is_file():
        raise EvalRunError(f"Config file not found: {cfg_path}")
    try:
        config = load_config(cfg_path)
    except EvalConfigError as exc:
        raise EvalRunError(str(exc)) from exc
    manifest = load_manifest(dataset)
    records = load_dataset(dataset)
    selected_split = split if split is not None else config.split
    if selected_split is not None and selected_split not in SPLITS:
        raise EvalRunError(f"split must be one of {SPLITS} or omitted.")
    selected = [r for r in records if selected_split is None or r["split"] == selected_split]
    selected_limit = limit if limit is not None else config.limit
    if selected_limit is not None:
        if selected_limit < 1:
            raise EvalRunError("limit must be a positive integer.")
        selected = selected[:selected_limit]
    if not selected:
        raise EvalRunError("No questions selected for this split/limit.")
    settings = Settings()
    if config.provider:
        settings = settings.model_copy(update={"llm_provider": config.provider})
    try:
        provider = build_provider(settings)
    except ProviderConfigError as exc:
        raise EvalRunError(str(exc)) from exc
    db = Database(settings.database_url)
    title = f"eval-{config.name}-{manifest.get('dataset', 'dataset')}-{manifest.get('version', '')}"
    output = Path(out_path) if out_path is not None else default_output_path(config.name)
    notebook_id = ""
    sources: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    notebook_removed = False
    cleanup_error: str | None = None
    report: dict[str, Any] | None = None
    try:
        migrate(settings.database_url)
        await db.open()
        notebook_id, sources, chunks = await _prepare_notebook(
            db, provider, manifest, title, REPO_ROOT
        )
        chunks_by_id = {str(chunk["id"]): chunk for chunk in chunks}
        stored_chunk_ids = set(chunks_by_id)
        gold, unresolved = resolve_gold_chunks(selected, chunks)
        unresolved_by_id: dict[str, list[str]] = {}
        for entry in unresolved:
            unresolved_by_id.setdefault(entry["id"], []).append(entry["quote"])
        gold_quotes_by_id: dict[str, list[dict[str, Any]]] = {}
        for record in selected:
            if not record["expected"].get("answerable"):
                continue
            quotes = list(record["expected"].get("evidence_quotes") or [])
            resolved, _ = match_quotes_to_chunks(quotes, chunks)
            gold_quotes_by_id[str(record["id"])] = [
                {"quote": quote, "chunk_ids": resolved.get(quote, [])} for quote in quotes
            ]
        metric_config = replace(
            config.retrieval,
            evidence_k=max(config.metric_k, config.retrieval.evidence_k),
        )
        for index, record in enumerate(selected, start=1):
            item = await _evaluate_record(
                db,
                notebook_id,
                record,
                chunks_by_id,
                stored_chunk_ids,
                gold,
                gold_quotes_by_id,
                unresolved_by_id,
                provider,
                settings,
                config,
                metric_config,
            )
            items.append(item)
            if progress is not None:
                progress(index, len(selected), item)
        report = _build_report(
            dataset_path=dataset,
            config_path=cfg_path,
            config=config,
            manifest=manifest,
            selected=selected,
            split=selected_split,
            limit=selected_limit,
            items=items,
            unresolved=unresolved,
            notebook_id=notebook_id,
            sources=sources,
            provider=provider,
            settings=settings,
            repo_root=REPO_ROOT,
        )
    finally:
        if notebook_id:
            try:
                await _delete_eval_notebook(db, title)
                notebook_removed = True
            except Exception as exc:  # noqa: BLE001 - cleanup warning only
                cleanup_error = f"{type(exc).__name__}: {exc}"
                logger.warning("Could not remove eval notebook %s: %s", title, exc)
        try:
            await provider.aclose()
        except Exception:  # noqa: BLE001 - best-effort provider shutdown
            logger.warning("Provider close failed", exc_info=True)
        try:
            await db.close()
        except Exception:  # noqa: BLE001 - best-effort pool shutdown
            logger.warning("Database pool close failed", exc_info=True)
    assert report is not None
    report["setup"]["notebook_removed"] = notebook_removed
    if cleanup_error is not None:
        report["setup"]["cleanup_error"] = cleanup_error
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report, output
