"""Pure unit tests for agent contracts: fallback copy, envelopes, provenance."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import UUID

from app.agent.contracts import (
    FALLBACK_MESSAGES,
    MAX_ERROR_CHARS,
    ToolError,
    answer_char_limit,
    answer_is_proven,
    context_token_budget,
    error_envelope,
    jsonable,
    normalize_text,
    per_turn_tool_limit,
    safe_error_message,
    success_envelope,
    usage_tokens,
)

CHUNK_ID = "11111111-1111-4111-8111-111111111111"


def test_fallback_messages_match_api_contract() -> None:
    assert FALLBACK_MESSAGES == {
        "budget_exceeded": (
            "The study assistant stopped because it reached its safety limit (budget). "
            "Try a narrower request."
        ),
        "invalid_output": (
            "The study assistant couldn't produce a valid, grounded response. Please try again."
        ),
        "error": "The study assistant ran into a problem and stopped. Please try again.",
    }


def test_success_envelope_is_canonical_and_jsonable() -> None:
    envelope = success_envelope({"chunk_id": UUID(CHUNK_ID), "count": 2})
    assert envelope == {"ok": True, "result": {"chunk_id": CHUNK_ID, "count": 2}}


def test_error_envelope_normalizes_and_bounds() -> None:
    envelope = error_envelope("not_found", "  Source   not found. ")
    assert envelope == {"ok": False, "error": {"code": "not_found", "message": "Source not found."}}
    unknown = error_envelope("made_up_code", "x")
    assert unknown["error"]["code"] == "internal_error"
    blank = error_envelope("not_found", "   ")
    assert blank["error"]["message"] == "The tool failed."
    long_error = error_envelope("internal_error", "e" * 1000)
    assert len(long_error["error"]["message"]) <= MAX_ERROR_CHARS


def test_jsonable_handles_nested_structures() -> None:
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    value = jsonable({"id": UUID(CHUNK_ID), "when": moment, "day": date(2026, 1, 2)})
    assert value == {
        "id": CHUNK_ID,
        "when": moment.isoformat(),
        "day": "2026-01-02",
    }
    assert jsonable((1, {UUID(CHUNK_ID)})) == [1, [CHUNK_ID]]


def test_normalize_text_collapses_case_whitespace_and_quotes() -> None:
    assert normalize_text("  Hello   WORLD\n") == "hello world"
    assert normalize_text('"Hello"') == "hello"
    assert normalize_text("“quoted”") == "quoted"
    assert normalize_text("ﬁle") == "file"
    assert normalize_text("   ") == ""


def test_answer_is_proven_accepts_learner_substring_variants() -> None:
    learner = ["What do plants use to make food?", "Plants use chlorophyll to make food."]
    assert answer_is_proven("chlorophyll", learner) is True
    assert answer_is_proven("  CHLOROPHYLL  ", learner) is True
    assert answer_is_proven("Plants use chlorophyll", learner) is True
    assert answer_is_proven("what do plants use", learner) is True


def test_answer_is_proven_handles_quotes_and_unicode() -> None:
    assert answer_is_proven('"photosynthesis"', ['The answer is "photosynthesis".']) is True
    assert answer_is_proven("cafe\u0301", ["Answer: café"]) is True
    assert answer_is_proven("ANSWER: 4", ["Answer: 4"]) is True


def test_answer_is_proven_denies_non_learner_or_absent_text() -> None:
    assert answer_is_proven("Paris", ["What is the capital of France?"]) is False
    assert answer_is_proven("chlorophyll", ["What do plants use?"]) is False
    assert answer_is_proven("", ["anything"]) is False
    assert answer_is_proven("   ", ["anything"]) is False
    assert answer_is_proven("4", []) is False
    # A source/tool excerpt is not provenance unless the learner actually wrote it.
    source_text = "The fixture code is cobalt-lantern-42."
    assert answer_is_proven("cobalt-lantern-42", ["Summarize the source."]) is False
    assert answer_is_proven("cobalt-lantern-42", [source_text]) is True


def test_usage_tokens_accepts_both_provider_naming_styles() -> None:
    assert usage_tokens({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}) == (
        10,
        5,
    )
    assert usage_tokens({"input_tokens": 7, "output_tokens": 3}) == (7, 3)
    assert usage_tokens({"input_tokens": 9, "prompt_tokens": 2}) == (9, 0)
    assert usage_tokens({}) == (0, 0)
    assert usage_tokens(None) == (0, 0)
    assert usage_tokens({"input_tokens": "bad", "output_tokens": -4}) == (0, 0)


def test_tool_error_code_falls_back_when_unknown() -> None:
    assert ToolError("permission_denied", "no").code == "permission_denied"
    assert ToolError("nonsense", "no").code == "internal_error"
    assert ToolError("permission_denied", "no").message == "no"


def test_safe_error_message_collapses_blank_and_bounds() -> None:
    assert safe_error_message(ValueError("  a \n b  ")) == "a b"
    assert safe_error_message(ValueError("")) == "ValueError"
    assert len(safe_error_message(RuntimeError("x" * 900))) <= MAX_ERROR_CHARS


def test_settings_accessors_tolerate_missing_or_bad_fields() -> None:
    empty = SimpleNamespace()
    assert per_turn_tool_limit(empty) == 4
    assert context_token_budget(empty) == 12000
    assert answer_char_limit(empty) == 6000

    invalid = SimpleNamespace(
        agent_max_tool_calls_per_turn=0,
        agent_context_tokens="bad",
        agent_max_answer_chars=-3,
    )
    assert per_turn_tool_limit(invalid) == 4
    assert context_token_budget(invalid) == 12000
    assert answer_char_limit(invalid) == 6000

    configured = SimpleNamespace(
        agent_max_tool_calls_per_turn=2,
        agent_context_tokens=500,
        agent_max_answer_chars=1000,
    )
    assert per_turn_tool_limit(configured) == 2
    assert context_token_budget(configured) == 500
    assert answer_char_limit(configured) == 1000

    legacy = SimpleNamespace(
        AGENT_MAX_TOOL_CALLS_PER_TURN=3,
        MAX_ANSWER_CHARS=400,
    )
    assert per_turn_tool_limit(legacy) == 3
    assert answer_char_limit(legacy) == 400
