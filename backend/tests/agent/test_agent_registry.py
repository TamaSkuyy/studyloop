"""Pure unit tests for the tool registry, argument parsing, and error mapping."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel, ConfigDict

from app.agent.citations import EvidenceRegistry
from app.agent.contracts import (
    MAX_TOOL_ARGUMENT_CHARS,
    EvidenceRef,
    ToolContext,
    ToolError,
    ToolOutcome,
    ToolSpec,
)
from app.agent.registry import (
    ToolRegistry,
    build_default_registry,
    classify_error,
    parse_arguments,
    requested_arguments,
    validation_error_message,
)
from app.errors import (
    ConflictError,
    GroundedAnswerError,
    InputError,
    NoSourcesError,
    NotFoundError,
    NotReadyError,
    PayloadTooLargeError,
    ProviderFailure,
)

CHUNK_ID = "11111111-1111-4111-8111-111111111111"
UNKNOWN_CHUNK_ID = "33333333-3333-4333-8333-333333333333"
QUESTION_ID = "44444444-4444-4444-8444-444444444444"
NOTEBOOK_ID = "55555555-5555-4555-8555-555555555555"


class _EchoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None = None
    mode: str = "ok"


async def _echo_handler(ctx: ToolContext, args: _EchoArgs) -> ToolOutcome:
    if args.mode == "not_found":
        raise NotFoundError("Source not found.")
    if args.mode == "not_ready":
        raise NotReadyError("Source is not ready yet.")
    if args.mode == "invalid":
        raise InputError("Query is invalid.")
    if args.mode == "too_large":
        raise PayloadTooLargeError("Payload is too large.")
    if args.mode == "conflict":
        raise ConflictError("Question is not in this quiz.")
    if args.mode == "provider":
        raise ProviderFailure("Provider failed (HTTP 503).")
    if args.mode == "grounded":
        raise GroundedAnswerError("The model did not return valid study material.")
    if args.mode == "permission":
        raise ToolError("permission_denied", "Not allowed.")
    if args.mode == "unexpected":
        raise RuntimeError("boom: internal detail")
    return ToolOutcome(
        result={"echo": args.value, "chunk_id": CHUNK_ID},
        evidence=[
            EvidenceRef(
                chunk_id=CHUNK_ID,
                source_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                source_title="Notes",
                heading="H",
                ordinal=0,
                snippet="s",
            )
        ],
        side_effect={"note_id": "n-1"} if args.mode == "write" else None,
    )


def _registry() -> ToolRegistry:
    return ToolRegistry(
        [
            ToolSpec(
                name="echo",
                description="Echo a value.",
                arguments_model=_EchoArgs,
                handler=_echo_handler,
            )
        ]
    )


def _ctx(
    *,
    learner_messages: tuple[str, ...] = (),
    registry: EvidenceRegistry | None = None,
) -> ToolContext:
    return ToolContext(
        conn=None,  # type: ignore[arg-type]
        notebook_id=UUID(NOTEBOOK_ID),
        registry=registry if registry is not None else EvidenceRegistry(),
        provider=None,  # type: ignore[arg-type]
        settings=SimpleNamespace(),
        run_id=uuid4(),
        conversation_id=uuid4(),
        learner_messages=learner_messages,
    )


def _execute(
    registry: ToolRegistry,
    name: str,
    arguments: object,
    *,
    ctx: ToolContext | None = None,
):
    return asyncio.run(registry.execute(name=name, raw_arguments=arguments, ctx=ctx or _ctx()))


# ---------------------------------------------------------------------------
# Argument parsing + error classification (pure)
# ---------------------------------------------------------------------------


def test_parse_arguments_accepts_empty_json_objects_and_dicts() -> None:
    assert parse_arguments(None) == ({}, None)
    assert parse_arguments("") == ({}, None)
    assert parse_arguments("   ") == ({}, None)
    assert parse_arguments('{"a": 1}') == ({"a": 1}, None)
    assert parse_arguments({"a": 1}) == ({"a": 1}, None)


def test_parse_arguments_rejects_bad_json_non_objects_and_oversize() -> None:
    parsed, error = parse_arguments("{not json")
    assert parsed == {} and error == "Tool arguments were not valid JSON."
    parsed, error = parse_arguments("[1, 2]")
    assert parsed == {} and error == "Tool arguments must be a JSON object."
    parsed, error = parse_arguments(["not", "a", "dict"])
    assert parsed == {} and error == "Tool arguments must be a JSON object."
    parsed, error = parse_arguments('{"value": "' + "x" * MAX_TOOL_ARGUMENT_CHARS + '"}')
    assert parsed == {} and error == "Tool arguments are too large."
    parsed, error = parse_arguments({"value": "x" * (MAX_TOOL_ARGUMENT_CHARS + 1)})
    assert parsed == {} and error == "Tool arguments are too large."


def test_requested_arguments_is_best_effort_for_trace_rows() -> None:
    assert requested_arguments('{"a": 1}') == {"a": 1}
    assert requested_arguments("not json") == {}
    assert requested_arguments(None) == {}
    assert requested_arguments([1]) == {}


def test_classify_error_maps_domain_errors_to_safe_codes() -> None:
    assert classify_error(NotFoundError("Source not found.")) == (
        "not_found",
        "Source not found.",
    )
    assert classify_error(NotReadyError("Source is not ready yet.")) == (
        "not_ready",
        "Source is not ready yet.",
    )
    assert classify_error(NoSourcesError("Add a ready source first."))[0] == "not_ready"
    assert classify_error(InputError("Bad input.")) == ("invalid_arguments", "Bad input.")
    assert classify_error(PayloadTooLargeError("Too big.")) == ("too_large", "Too big.")
    assert classify_error(ConflictError("Conflict.")) == ("conflict", "Conflict.")
    assert classify_error(ProviderFailure("Provider failed (HTTP 503).")) == (
        "internal_error",
        "Provider failed (HTTP 503).",
    )
    assert classify_error(GroundedAnswerError("Invalid material."))[0] == "internal_error"
    assert classify_error(ToolError("permission_denied", "Not allowed.")) == (
        "permission_denied",
        "Not allowed.",
    )
    # Unexpected exceptions never leak their message.
    assert classify_error(RuntimeError("boom: secret detail")) == (
        "internal_error",
        "The tool failed.",
    )


def test_validation_error_message_is_readable_and_bounded() -> None:
    with pytest.raises(Exception) as captured:
        _EchoArgs.model_validate({"mode": 1, "extra": True})
    message = validation_error_message(captured.value)
    assert "mode" in message
    assert "extra" in message
    assert len(message) <= 400


# ---------------------------------------------------------------------------
# Default registry definitions
# ---------------------------------------------------------------------------


def test_default_registry_exposes_the_nine_spec_tools() -> None:
    registry = build_default_registry()
    assert len(registry) == 9
    assert registry.names() == (
        "list_sources",
        "search_sources",
        "read_source",
        "get_progress",
        "plan_study_session",
        "create_quiz",
        "create_flashcards",
        "grade_answer",
        "write_note",
    )
    definitions = registry.definitions()
    assert [definition.name for definition in definitions] == list(registry.names())
    for definition in definitions:
        assert definition.description
        assert isinstance(definition.parameters, dict)
        assert definition.parameters.get("type") == "object"
        assert definition.parameters.get("additionalProperties") is False


def test_default_registry_schemas_have_expected_required_fields() -> None:
    registry = build_default_registry()
    required = {
        name: set(registry.get(name).arguments_model.model_json_schema().get("required", []))
        for name in registry.names()
    }
    assert required["list_sources"] == set()
    assert required["search_sources"] == {"query"}
    assert required["read_source"] == {"source_id"}
    assert required["get_progress"] == set()
    assert required["plan_study_session"] == set()
    assert required["create_quiz"] == set()
    assert required["create_flashcards"] == set()
    assert required["grade_answer"] == {"question_id", "answer"}
    assert required["write_note"] == {"text"}


# ---------------------------------------------------------------------------
# Execution + error mapping
# ---------------------------------------------------------------------------


def test_execute_unknown_tool_is_invalid_arguments() -> None:
    execution = _execute(_registry(), "missing_tool", "{}")
    assert execution.ok is False
    assert execution.envelope == {
        "ok": False,
        "error": {"code": "invalid_arguments", "message": "Unknown tool."},
    }
    assert execution.error_code == "invalid_arguments"
    assert execution.arguments == {}


def test_execute_bad_arguments_never_calls_the_handler() -> None:
    registry = _registry()
    for raw, expected in (
        ("{not json", "Tool arguments were not valid JSON."),
        ("[1, 2]", "Tool arguments must be a JSON object."),
        ('{"extra": 1}', None),
    ):
        execution = _execute(registry, "echo", raw)
        assert execution.ok is False
        assert execution.error_code == "invalid_arguments"
        assert execution.envelope["error"]["code"] == "invalid_arguments"
        if expected is not None:
            assert execution.envelope["error"]["message"] == expected
        else:
            assert "extra" in execution.envelope["error"]["message"]


@pytest.mark.parametrize(
    ("mode", "code"),
    [
        ("not_found", "not_found"),
        ("not_ready", "not_ready"),
        ("invalid", "invalid_arguments"),
        ("too_large", "too_large"),
        ("conflict", "conflict"),
        ("provider", "internal_error"),
        ("grounded", "internal_error"),
        ("permission", "permission_denied"),
        ("unexpected", "internal_error"),
    ],
)
def test_execute_maps_handler_errors_to_safe_envelopes(mode: str, code: str) -> None:
    execution = _execute(_registry(), "echo", json.dumps({"mode": mode}))
    assert execution.ok is False
    assert execution.envelope["ok"] is False
    assert execution.envelope["error"]["code"] == code
    assert execution.error_code == code
    assert execution.error_message == execution.envelope["error"]["message"]
    if mode == "unexpected":
        assert execution.envelope["error"]["message"] == "The tool failed."
        assert "boom" not in json.dumps(execution.envelope)
    assert execution.evidence == []
    assert execution.side_effect is None


def test_execute_success_returns_envelope_summary_evidence_and_side_effect() -> None:
    execution = _execute(_registry(), "echo", '{"value": "hi", "mode": "write"}')
    assert execution.ok is True
    assert execution.envelope == {
        "ok": True,
        "result": {"echo": "hi", "chunk_id": CHUNK_ID},
    }
    assert execution.summary == {"echo": "hi", "chunk_id": CHUNK_ID}
    assert execution.error_code is None
    assert execution.error_message is None
    assert execution.arguments == {"value": "hi", "mode": "write"}
    assert [ref.chunk_id for ref in execution.evidence] == [CHUNK_ID]
    assert execution.side_effect == {"note_id": "n-1"}
    assert execution.latency_ms >= 0


def test_duplicate_tool_names_are_rejected() -> None:
    spec = ToolSpec(name="echo", description="d", arguments_model=_EchoArgs, handler=_echo_handler)
    with pytest.raises(ValueError, match="Duplicate tool name"):
        ToolRegistry([spec, spec])


# ---------------------------------------------------------------------------
# Guard rails enforced before services are touched
# ---------------------------------------------------------------------------


def test_grade_answer_denies_answers_the_learner_did_not_write() -> None:
    registry = build_default_registry()
    ctx = _ctx(learner_messages=("What is the capital of France?",))
    execution = _execute(
        registry,
        "grade_answer",
        json.dumps({"question_id": QUESTION_ID, "answer": "Paris"}),
        ctx=ctx,
    )
    assert execution.ok is False
    assert execution.error_code == "permission_denied"
    assert "learner" in execution.envelope["error"]["message"]


def test_grade_answer_denies_tool_or_source_text_not_in_learner_messages() -> None:
    registry = build_default_registry()
    ctx = _ctx(learner_messages=("Read the source and quiz me.",))
    execution = _execute(
        registry,
        "grade_answer",
        json.dumps({"question_id": QUESTION_ID, "answer": "cobalt-lantern-42"}),
        ctx=ctx,
    )
    assert execution.ok is False
    assert execution.error_code == "permission_denied"


def test_grade_answer_rejects_bad_arguments_before_provenance() -> None:
    registry = build_default_registry()
    ctx = _ctx(learner_messages=("The answer is 4.",))
    for payload in (
        {"question_id": "not-a-uuid", "answer": "4"},
        {"question_id": QUESTION_ID, "answer": ""},
        {"question_id": QUESTION_ID, "answer": "4", "source": "learner"},
    ):
        execution = _execute(registry, "grade_answer", json.dumps(payload), ctx=ctx)
        assert execution.ok is False
        assert execution.error_code == "invalid_arguments"


def test_write_note_denies_evidence_not_surfaced_in_run() -> None:
    registry = build_default_registry()
    execution = _execute(
        registry,
        "write_note",
        json.dumps({"text": "A note.", "evidence_chunk_ids": [UNKNOWN_CHUNK_ID]}),
        ctx=_ctx(),
    )
    assert execution.ok is False
    assert execution.error_code == "permission_denied"
    assert "surfaced" in execution.envelope["error"]["message"]


def test_write_note_rejects_blank_text_and_bad_evidence_ids() -> None:
    registry = build_default_registry()
    blank = _execute(registry, "write_note", json.dumps({"text": "   "}), ctx=_ctx())
    assert blank.ok is False
    assert blank.error_code == "invalid_arguments"
    bad_ids = _execute(
        registry,
        "write_note",
        json.dumps({"text": "A note.", "evidence_chunk_ids": ["not-a-uuid"]}),
        ctx=_ctx(),
    )
    assert bad_ids.ok is False
    assert bad_ids.error_code == "invalid_arguments"


def test_search_sources_validates_args_before_retrieval() -> None:
    registry = build_default_registry()
    for payload in (
        {},
        {"query": ""},
        {"query": "x", "k": 99},
        {"query": "x", "unexpected": True},
    ):
        execution = _execute(registry, "search_sources", json.dumps(payload))
        assert execution.ok is False
        assert execution.error_code == "invalid_arguments"


def test_read_source_rejects_non_uuid_and_bad_limit() -> None:
    registry = build_default_registry()
    for payload in (
        {"source_id": "not-a-uuid"},
        {"source_id": CHUNK_ID, "limit": 99},
        {"source_id": CHUNK_ID, "limit": 0},
        {"source_id": CHUNK_ID, "after_ordinal": -1},
    ):
        execution = _execute(registry, "read_source", json.dumps(payload))
        assert execution.ok is False
        assert execution.error_code == "invalid_arguments"
