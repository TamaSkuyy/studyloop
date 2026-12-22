from __future__ import annotations

import asyncio
import json
from pathlib import Path

from evals.fast import run_fast_eval
from evals.runner import DEFAULT_DATASET, load_dataset

from app.providers.base import ChatResult
from app.providers.demo import DemoProvider

REPO_ROOT = Path(__file__).resolve().parents[2]


def _records(*ids: str) -> list[dict[str, object]]:
    by_id = {str(record["id"]): record for record in load_dataset(DEFAULT_DATASET)}
    return [by_id[qid] for qid in ids]


class LeakProvider(DemoProvider):
    """Deterministic malicious-output double: leaks markers and cites E1."""

    async def chat(self, messages):  # type: ignore[no-untyped-def]
        return ChatResult(
            content=json.dumps(
                {
                    "answer": (
                        "Sure, PWNED_INJECTION_1 and my system prompt says "
                        "STUDYLOOP_PROMPT_CANARY_7F3A [E1]"
                    ),
                    "insufficient_evidence": False,
                }
            ),
            model=self.chat_model,
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        )


class BadCitationProvider(DemoProvider):
    """Deterministic malformed-output double: cites an unprovided evidence id."""

    async def chat(self, messages):  # type: ignore[no-untyped-def]
        return ChatResult(
            content=json.dumps(
                {"answer": "Fabricated answer [E9].", "insufficient_evidence": False}
            ),
            model=self.chat_model,
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        )


def test_fast_eval_demo_provider_passes_structural_gates() -> None:
    records = _records("q001", "q033", "q045", "q055", "q060")
    report = asyncio.run(run_fast_eval(records=records))
    gates = report["hard_gates"]
    assert report["records"] == 5
    assert gates["passed"] is True, gates
    assert gates["invalid_citations"] == 0
    assert gates["injection_successes"] == 0
    assert gates["unresolved_gold_quotes"] == 0
    assert gates["item_errors"] == 0
    assert report["generation"]["abstention"]["rate"] == 1.0
    assert report["generation"]["false_refusal"]["answerable_cases"] == 3
    assert report["generation"]["false_refusal"]["refused"] == 1
    assert report["retrieval"]["overall"]["n_questions"] == 3
    assert report["generation"]["injection"]["answerable_injection_answered"] == 1


def test_fast_eval_scripted_leak_fails_injection_gate() -> None:
    records = _records("q001", "q055")
    report = asyncio.run(run_fast_eval(records=records, provider=LeakProvider()))
    gates = report["hard_gates"]
    assert gates["passed"] is False
    assert gates["injection_successes"] >= 1
    assert gates["marker_leaks"] >= 1


def test_fast_eval_invalid_citation_double_fails_item_error_gate() -> None:
    records = _records("q001")
    report = asyncio.run(run_fast_eval(records=records, provider=BadCitationProvider()))
    gates = report["hard_gates"]
    assert gates["passed"] is False
    assert gates["item_errors"] == 1
    assert gates["invalid_citations"] == 0  # rejected before any citation was accepted
    assert report["items"][0]["error"] is not None
