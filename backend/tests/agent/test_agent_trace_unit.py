"""Pure unit tests for trace redaction, payload bounds, and run summaries."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from pydantic import SecretStr

from app.agent.trace import (
    MAX_STORED_STRING,
    REDACTED,
    TRUNCATION_SUFFIX,
    bound_json,
    estimate_run_cost,
    redact,
    run_summary,
    summarize_tool_result,
    truncate_text,
)

LLM_KEY = "llm-secret-value-42"
EMBED_KEY = "embed-secret-99"
TERM = "synth-secret-term"


def _settings(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "llm_api_key": LLM_KEY,
        "embedding_api_key": EMBED_KEY,
        "secret_redaction_terms": f"{TERM}, ab",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_redact_replaces_configured_secrets_recursively() -> None:
    payload = {
        "note": f"key is {LLM_KEY} here",
        "nested": [EMBED_KEY, {"term": f"prefix-{TERM}-suffix"}],
        "count": 3,
        "normal": "nothing secret",
        "flag": None,
    }
    redacted = redact(payload, _settings())
    assert redacted["note"] == f"key is {REDACTED} here"
    assert redacted["nested"][0] == REDACTED
    assert redacted["nested"][1]["term"] == f"prefix-{REDACTED}-suffix"
    assert redacted["count"] == 3
    assert redacted["normal"] == "nothing secret"
    assert redacted["flag"] is None
    # The input payload is not mutated.
    assert LLM_KEY in payload["note"]


def test_redact_handles_secretstr_and_terms_only_when_long_enough() -> None:
    settings = SimpleNamespace(
        llm_api_key=SecretStr(LLM_KEY),
        embedding_api_key=None,
        secret_redaction_terms="ab,xy,x",
    )
    assert redact(f"a {LLM_KEY} b", settings) == f"a {REDACTED} b"
    # Terms shorter than four characters are ignored.
    assert redact("ab xy x", settings) == "ab xy x"


def test_redact_masks_key_shaped_tokens_without_config() -> None:
    assert redact("token sk-abcdefgh12345678 end", SimpleNamespace()) == (f"token {REDACTED} end")
    assert redact("short sk-abc stays", SimpleNamespace()) == "short sk-abc stays"
    assert redact(7, SimpleNamespace()) == 7


def test_redact_sorts_longest_secret_first() -> None:
    settings = SimpleNamespace(
        llm_api_key="secret-part",
        embedding_api_key="secret-part-and-more",
        secret_redaction_terms=None,
    )
    assert redact("value=secret-part-and-more", settings) == f"value={REDACTED}"


def test_truncate_text_bounds_with_marker() -> None:
    assert truncate_text("short", 10) == "short"
    bounded = truncate_text("x" * 20, 10)
    assert bounded.startswith("x" * 10)
    assert bounded.endswith(TRUNCATION_SUFFIX)


def test_bound_json_truncates_long_strings_and_payloads() -> None:
    settings = _settings()
    long_value = bound_json({"text": "x" * 5000}, settings, max_chars=8000)
    assert long_value["text"].endswith(TRUNCATION_SUFFIX)
    assert len(long_value["text"]) == MAX_STORED_STRING + len(TRUNCATION_SUFFIX)

    oversized = bound_json({"a": "y" * 300}, settings, max_chars=100)
    assert oversized["truncated"] is True
    assert len(oversized["preview"]) <= 100

    assert bound_json(["list"], settings, max_chars=100) == {"value": ["list"]}
    assert bound_json("scalar", settings, max_chars=100) == {"value": "scalar"}
    assert bound_json({"a": f"x {LLM_KEY}"}, settings, max_chars=1000)["a"] == f"x {REDACTED}"


def test_summarize_tool_result_drops_bulky_text_and_bounds_lists() -> None:
    result = {
        "results": [
            {
                "chunk_id": f"chunk-{index}",
                "source_title": "Cells",
                "text": "long evidence " * 50,
                "snippet": "long evidence " * 50,
                "score": index / 10,
                "heading": "h" * 400,
            }
            for index in range(7)
        ],
        "note": "n" * 500,
        "status": "ok",
        "quiz_id": "q-1",
    }
    summary = summarize_tool_result(result)
    assert summary["truncated"] is True
    assert len(summary["results"]) == 5
    first = summary["results"][0]
    assert first["chunk_id"] == "chunk-0"
    assert first["source_title"] == "Cells"
    assert first["score"] == 0.0
    assert "text" not in first
    assert "snippet" not in first
    assert first["heading"].startswith("h" * 160)
    assert len(first["heading"]) <= 160 + len(TRUNCATION_SUFFIX)
    assert summary["note"].startswith("n" * 160)
    assert len(summary["note"]) <= 160 + len(TRUNCATION_SUFFIX)
    assert summary["status"] == "ok"
    assert summary["quiz_id"] == "q-1"


def test_summarize_tool_result_handles_non_mapping_and_error_envelopes() -> None:
    assert summarize_tool_result([{"a": 1}, {"b": 2}]) == {"items": [{"a": 1}, {"b": 2}]}
    assert summarize_tool_result("hello") == {"value": "hello"}
    assert summarize_tool_result(42) == {"value": 42}
    error_summary = summarize_tool_result(
        {"ok": False, "error": {"code": "not_found", "message": "m" * 400}}
    )
    assert error_summary == {
        "ok": False,
        "error": {"code": "not_found", "message": "m" * 160 + TRUNCATION_SUFFIX},
    }


def test_estimate_run_cost_uses_configured_prices_or_none() -> None:
    priced = SimpleNamespace(price_input_usd_per_1m=2.0, price_output_usd_per_1m=8.0)
    assert estimate_run_cost(1000, 500, priced) == 0.006
    assert estimate_run_cost(0, 0, priced) is None

    input_only = SimpleNamespace(price_input_usd_per_1m=2.0, price_output_usd_per_1m=0.0)
    assert estimate_run_cost(1000, 500, input_only) == 0.002

    unpriced = SimpleNamespace(price_input_usd_per_1m=0.0, price_output_usd_per_1m=0.0)
    assert estimate_run_cost(1000, 500, unpriced) is None
    assert estimate_run_cost(1000, 500, SimpleNamespace()) is None

    legacy = SimpleNamespace(llm_input_price_per_million=2.0, llm_output_price_per_million=8.0)
    assert estimate_run_cost(1000, 500, legacy) == 0.006


def test_run_summary_shape_excludes_error_message_and_adds_cost() -> None:
    row = {
        "id": "11111111-1111-4111-8111-111111111111",
        "notebook_id": "22222222-2222-4222-8222-222222222222",
        "conversation_id": "33333333-3333-4333-8333-333333333333",
        "status": "completed",
        "result_kind": "grounded_answer",
        "model": "demo-extractive-v1",
        "prompt_version": "m2-agent-v1",
        "started_at": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        "finished_at": datetime(2026, 1, 2, 3, 4, 6, tzinfo=UTC),
        "step_count": 2,
        "tool_call_count": 1,
        "input_tokens": 1000,
        "output_tokens": 500,
        "latency_ms": 1000,
        "error_code": None,
        "error_message": "must not leak into the list summary",
    }
    summary = run_summary(
        row, SimpleNamespace(price_input_usd_per_1m=2.0, price_output_usd_per_1m=8.0)
    )
    assert set(summary) == {
        "id",
        "notebook_id",
        "conversation_id",
        "status",
        "result_kind",
        "model",
        "prompt_version",
        "started_at",
        "finished_at",
        "step_count",
        "tool_call_count",
        "input_tokens",
        "output_tokens",
        "latency_ms",
        "cost_usd",
        "error_code",
    }
    assert "error_message" not in summary
    assert summary["id"] == row["id"]
    assert summary["status"] == "completed"
    assert summary["result_kind"] == "grounded_answer"
    assert summary["latency_ms"] == 1000
    assert summary["cost_usd"] == 0.006
    assert isinstance(summary["started_at"], str)
    assert isinstance(summary["finished_at"], str)
    assert summary["error_code"] is None


def test_run_summary_tolerates_missing_values_and_unpriced_settings() -> None:
    row = {
        "id": "11111111-1111-4111-8111-111111111111",
        "notebook_id": "22222222-2222-4222-8222-222222222222",
        "conversation_id": "33333333-3333-4333-8333-333333333333",
        "status": "error",
        "result_kind": None,
        "model": "",
        "prompt_version": "m2-agent-v1",
        "started_at": None,
        "finished_at": None,
        "step_count": None,
        "tool_call_count": None,
        "input_tokens": None,
        "output_tokens": None,
        "latency_ms": None,
        "error_code": "provider_error",
        "error_message": "ignored",
    }
    summary = run_summary(row, SimpleNamespace())
    assert summary["result_kind"] is None
    assert summary["started_at"] is None
    assert summary["finished_at"] is None
    assert summary["step_count"] == 0
    assert summary["tool_call_count"] == 0
    assert summary["input_tokens"] == 0
    assert summary["output_tokens"] == 0
    assert summary["latency_ms"] == 0
    assert summary["cost_usd"] is None
    assert summary["error_code"] == "provider_error"
