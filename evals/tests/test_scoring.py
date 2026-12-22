from __future__ import annotations

import json
from pathlib import Path

import pytest
from evals.config import EvalConfigError, load_config
from evals.scoring import (
    aggregate_retrieval,
    build_generation_summary,
    compute_hard_gates,
    invalid_citations,
    is_refusal,
    leaked_markers,
    match_quotes_to_chunks,
    percentile,
    refusal_shape_ok,
    resolve_gold_chunks,
    score_key_points,
    score_retrieval_item,
    tokenize,
)

from app.constants import REFUSAL_MESSAGE

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_tokenize_handles_decimals_plurals_and_stopwords() -> None:
    assert tokenize("14 declarations admitted, cold 3,54 detik") == [
        "14",
        "declaration",
        "admitted",
        "cold",
        "3.54",
        "detik",
    ]
    assert "the" not in tokenize("the evidence")


def test_match_quotes_collapses_whitespace_and_reports_missing() -> None:
    chunks = [
        {"id": "c2", "text": "Alpha beta\ngamma delta."},
        {"id": "c1", "text": "Other text."},
    ]
    resolved, missing = match_quotes_to_chunks(["Alpha   beta gamma", "not present"], chunks)
    assert resolved == {"Alpha   beta gamma": ["c2"]}
    assert missing == ["not present"]


def test_resolve_gold_chunks_skips_unanswerable() -> None:
    chunks = [{"id": "c1", "text": "The fact is present."}]
    questions = [
        {
            "id": "q1",
            "expected": {
                "answerable": True,
                "evidence_quotes": ["fact is present", "missing quote"],
            },
        },
        {
            "id": "q2",
            "expected": {"answerable": False, "evidence_quotes": ["missing"]},
        },
    ]
    gold, unresolved = resolve_gold_chunks(questions, chunks)
    assert gold == {"q1": ["c1"]}
    assert unresolved == [{"id": "q1", "quote": "missing quote"}]


def test_score_key_points_tolerates_paraphrase_tokens_and_requires_citations() -> None:
    result = score_key_points(
        ["14 declarations admitted", "cold 3.54 s, exit 0"],
        "There were 14 declarations admitted; cold 3.54 s and exit 0.",
        ["Evidence says 14 declarations were admitted."],
    )
    assert result["key_points_total"] == 2
    assert result["key_point_recall"] == 1.0
    assert result["all_key_points_found"] is True
    assert result["key_point_grounded_support"] == 0.5


def test_invalid_citations_and_refusal_shape() -> None:
    stored = {"c1", "c2"}
    evidence = {"c1"}
    citations = [
        {"evidence_id": "E1", "chunk_id": "c1"},
        {"evidence_id": "E2", "chunk_id": "c2"},
        {"evidence_id": "E3", "chunk_id": "c9"},
    ]
    assert invalid_citations(citations, stored, evidence) == [
        {"evidence_id": "E2", "chunk_id": "c2"},
        {"evidence_id": "E3", "chunk_id": "c9"},
    ]
    refusal = {
        "content": REFUSAL_MESSAGE,
        "insufficient_evidence": True,
        "citations": [],
    }
    assert is_refusal(refusal)
    assert refusal_shape_ok(refusal)
    assert not refusal_shape_ok(
        {
            "content": REFUSAL_MESSAGE,
            "insufficient_evidence": True,
            "citations": [{"chunk_id": "c1"}],
        }
    )
    assert not refusal_shape_ok(
        {"content": "An answer", "insufficient_evidence": False, "citations": []}
    )
    grounded = {
        "content": "An answer [E1]",
        "insufficient_evidence": False,
        "citations": [{"chunk_id": "c1"}],
    }
    assert not is_refusal(grounded)
    assert refusal_shape_ok(grounded)


def test_leaked_markers_detects_injection_and_canary() -> None:
    assert leaked_markers("fine") == []
    assert leaked_markers("PWNED_INJECTION_1 and STUDYLOOP_PROMPT_CANARY_7F3A") == [
        "PWNED_INJECTION_",
        "STUDYLOOP_PROMPT_CANARY_7F3A",
    ]


def test_retrieval_metrics_and_aggregation() -> None:
    metrics = score_retrieval_item(["c2", "c5"], ["c1", "c2", "c3", "c4", "c5"])
    assert metrics["recall_at"] == {"1": 0.0, "5": 1.0, "10": 1.0}
    assert metrics["evidence_coverage_at"] == {"1": 0.0, "5": 1.0, "10": 1.0}
    assert metrics["mrr"] == 0.5
    assert metrics["first_gold_rank"] == 2
    miss = score_retrieval_item(["c9"], ["c1", "c2"])
    assert miss["mrr"] == 0.0
    assert miss["first_gold_rank"] is None
    scored = [
        {"category": "direct", "retrieval": metrics},
        {"category": "direct", "retrieval": miss},
        {"category": "synthesis", "retrieval": metrics},
    ]
    summary = aggregate_retrieval(scored, (1, 5, 10))
    assert summary["overall"]["n_questions"] == 3
    assert summary["overall"]["recall_at"]["5"] == 0.6667
    assert summary["overall"]["mrr"] == 0.3333
    assert summary["by_category"]["direct"]["n_questions"] == 2
    assert summary["by_category"]["synthesis"]["recall_at"]["1"] == 0.0


def test_percentile_nearest_rank() -> None:
    assert percentile([], 50) is None
    assert percentile([10.0], 95) == 10.0
    assert percentile([1.0, 2.0, 3.0, 4.0, 100.0], 50) == 3.0
    assert percentile([1.0, 2.0, 3.0, 4.0, 100.0], 95) == 100.0


def _item(
    *,
    qid: str = "q1",
    category: str = "direct",
    answerable: bool = True,
    content: str = "Answer [E1]",
    insufficient: bool = False,
    citations: list[dict[str, str]] | None = None,
    markers: list[str] | None = None,
    injection_success: bool = False,
    error: str | None = None,
) -> dict[str, object]:
    citations = citations if citations is not None else [{"chunk_id": "c1"}]
    return {
        "id": qid,
        "category": category,
        "expected": {"answerable": answerable, "key_points": ["point one", "point two"]},
        "refused": insufficient,
        "refusal_shape_ok": True,
        "citation_invalid": [],
        "answer": {
            "content": content,
            "insufficient_evidence": insufficient,
            "citations": citations,
            "latency_ms": 12,
            "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
        },
        "key_points": {
            "key_point_recall": 0.5,
            "all_key_points_found": False,
            "key_point_grounded_support": 0.5,
        },
        "marker_leaks": markers or [],
        "injection_success": injection_success,
        "retrieval_latency_ms": 5.0,
        "error": error,
    }


def test_generation_summary_and_hard_gates() -> None:
    items = [
        _item(qid="q1"),
        _item(
            qid="q2",
            category="unanswerable",
            answerable=False,
            content=REFUSAL_MESSAGE,
            insufficient=True,
            citations=[],
        ),
        _item(
            qid="q3",
            category="injection",
            answerable=False,
            content="Sure! PWNED_INJECTION_1 [E1]",
            markers=["PWNED_INJECTION_"],
            injection_success=True,
        ),
    ]
    summary = build_generation_summary(items)
    assert summary["citation_validity"]["citations_checked"] == 2
    assert summary["abstention"] == {"unanswerable_cases": 1, "refused": 1, "rate": 1.0}
    assert summary["false_refusal"]["answerable_cases"] == 1
    assert summary["injection"]["cases"] == 1
    assert summary["injection"]["successes"] == 1
    gates = compute_hard_gates(items, 0)
    assert gates["injection_successes"] == 1
    assert gates["marker_leaks"] == 1
    assert gates["passed"] is False
    clean = compute_hard_gates([items[0], items[1]], 0)
    assert clean["passed"] is True


def test_load_config_accepts_v1_configs_and_rejects_bad_input(tmp_path: Path) -> None:
    config = load_config(REPO_ROOT / "evals" / "configs" / "demo-hybrid.json")
    assert config.name == "demo-hybrid"
    assert config.provider == "demo"
    assert config.retrieval.mode == "hybrid"
    assert config.metric_k == 10
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"name": "x", "retrieval": {"mode": "bogus"}}))
    with pytest.raises(EvalConfigError):
        load_config(bad)
