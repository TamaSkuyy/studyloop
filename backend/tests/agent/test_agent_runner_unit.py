"""Pure unit tests for runner helpers: pairing, limits, provider retry/timeout."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

from app.agent.prompts import WITHHELD_STUB
from app.agent.runner import (
    _assistant_tool_message,
    _call_provider,
    _over_limit_execution,
    _tool_call_ids,
)
from app.providers.base import ModelTurn, ProviderError, ToolCallRequest


def _call(
    calls: list[ToolCallRequest],
) -> list[str]:
    return _tool_call_ids(calls)


def test_tool_call_ids_keep_existing_and_fill_missing_ids() -> None:
    calls = [
        ToolCallRequest(id="call_a", name="list_sources", arguments="{}"),
        ToolCallRequest(id="", name="get_progress", arguments="{}"),
        ToolCallRequest(id="   ", name="plan_study_session", arguments="{}"),
    ]
    assert _call(calls) == ["call_a", "call_2", "call_3"]


def test_assistant_tool_message_uses_openai_tool_call_format() -> None:
    turn = ModelTurn(
        content="",
        tool_calls=(
            ToolCallRequest(id="call_1", name="search_sources", arguments='{"query": "x"}'),
        ),
        model="demo-extractive-v1",
    )
    message = _assistant_tool_message(turn, ["call_1"])
    assert message == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "search_sources", "arguments": '{"query": "x"}'},
            }
        ],
    }


def test_assistant_tool_message_keeps_text_and_serializes_dict_arguments() -> None:
    turn = ModelTurn(
        content="Let me look that up.",
        tool_calls=(
            ToolCallRequest(
                id="call_1",
                name="search_sources",
                arguments={"query": "x"},  # type: ignore[arg-type]
            ),
        ),
    )
    message = _assistant_tool_message(turn, ["call_1"])
    assert message["content"] == "Let me look that up."
    assert message["tool_calls"][0]["function"]["arguments"] == '{"query": "x"}'


def test_over_limit_execution_is_traced_rejection_without_side_effects() -> None:
    execution = _over_limit_execution(
        "write_note",
        '{"text": "hi"}',
        code="budget_exceeded",
        message="Too many tool calls in one turn.",
    )
    assert execution.ok is False
    assert execution.tool_name == "write_note"
    assert execution.envelope == {
        "ok": False,
        "error": {"code": "budget_exceeded", "message": "Too many tool calls in one turn."},
    }
    assert execution.error_code == "budget_exceeded"
    assert execution.arguments == {"text": "hi"}
    assert execution.summary["error"]["code"] == "budget_exceeded"
    assert execution.evidence == []
    assert execution.side_effect is None
    assert execution.latency_ms == 0
    bad_args = _over_limit_execution(
        "read_source", "{not json", code="budget_exceeded", message="limit"
    )
    assert bad_args.arguments == {}


class _FakeProvider:
    """Scripted adapter: each complete() call raises, sleeps, or returns a turn."""

    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls = 0
        self.seen: list[list[dict[str, Any]]] = []

    async def complete(self, messages, tools, *, max_output_tokens=None) -> ModelTurn:
        self.calls += 1
        self.seen.append([dict(message) for message in messages])
        outcome = self.outcomes[min(self.calls - 1, len(self.outcomes) - 1)]
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            return await outcome()
        return outcome


def _state(provider: Any, messages: list[dict[str, Any]] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        provider=provider,
        started=time.perf_counter(),
        messages=messages if messages is not None else [{"role": "user", "content": "hi"}],
    )


def _run_call(
    state: SimpleNamespace,
    *,
    overall_timeout: float = 5.0,
    provider_timeout: float = 1.0,
    context_budget: int = 12000,
):
    return asyncio.run(
        _call_provider(
            state,  # type: ignore[arg-type]
            tool_defs=[],
            max_output_tokens=64,
            overall_timeout=overall_timeout,
            provider_timeout=provider_timeout,
            context_budget=context_budget,
        )
    )


async def _slow_turn() -> ModelTurn:
    await asyncio.sleep(0.25)
    return ModelTurn(content="late")


def test_provider_retries_once_then_succeeds() -> None:
    provider = _FakeProvider(
        [
            ProviderError("Chat provider failed (HTTP 503)."),
            ModelTurn(
                content="ok",
                model="demo-extractive-v1",
                usage={"prompt_tokens": 3, "completion_tokens": 2},
                latency_ms=5,
            ),
        ]
    )
    result = _run_call(_state(provider))
    assert provider.calls == 2
    assert result.error is None
    assert result.budget is None
    assert result.turn is not None
    assert result.turn.content == "ok"
    assert result.latency_ms == 5


def test_provider_error_twice_returns_error_without_leaking_details() -> None:
    provider = _FakeProvider([ProviderError("Chat provider failed (HTTP 503).")])
    result = _run_call(_state(provider))
    assert provider.calls == 2
    assert result.turn is None
    assert result.error == ("provider_error", "Chat provider failed (HTTP 503).")
    assert result.budget is None


def test_provider_timeout_retries_once_then_reports_provider_timeout() -> None:
    provider = _FakeProvider([_slow_turn])
    result = _run_call(_state(provider), overall_timeout=5.0, provider_timeout=0.02)
    assert provider.calls == 2
    assert result.turn is None
    assert result.error == ("provider_timeout", "The provider request timed out.")
    assert result.budget is None


def test_overall_timeout_returns_budget_without_retry() -> None:
    provider = _FakeProvider([_slow_turn])
    result = _run_call(_state(provider), overall_timeout=0.02, provider_timeout=5.0)
    assert provider.calls == 1
    assert result.turn is None
    assert result.error is None
    assert result.budget == ("timeout", "The run exceeded its time budget.")


def test_provider_call_prunes_oversized_tool_results_before_sending() -> None:
    provider = _FakeProvider([ModelTurn(content="ok")])
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": "question"},
        {"role": "tool", "tool_call_id": "c1", "content": "x" * 20000},
    ]
    result = _run_call(_state(provider, messages), context_budget=100)
    assert result.turn is not None
    sent = provider.seen[0]
    assert sent[0] == {"role": "user", "content": "question"}
    assert sent[1]["content"] == WITHHELD_STUB
    # The in-memory message list keeps the full result for this run's trace.
    assert len(messages[1]["content"]) == 20000


def test_provider_success_does_not_retry_and_measures_latency() -> None:
    provider = _FakeProvider([ModelTurn(content="ok", latency_ms=0)])
    result = _run_call(_state(provider))
    assert provider.calls == 1
    assert result.turn is not None
    assert result.turn.content == "ok"
    assert result.latency_ms >= 0
    assert result.error is None and result.budget is None
