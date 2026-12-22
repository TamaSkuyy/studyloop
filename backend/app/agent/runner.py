"""The StudyLoop study agent loop: one bounded, traced run per learner message.

``run_agent_chat`` validates the message and conversation, persists the user
message and a running ``agent_run``, then loops: call the model with the tool
definitions; execute requested tool calls sequentially (validated, bounded,
traced); validate a tool-free turn's final JSON object against the run's
evidence registry; allow at most ``agent_max_repairs`` repair turns; and
persist exactly one terminal outcome. Expected failures (provider error/timeout,
budget, repeated tool errors, invalid output) become a persisted assistant
fallback message and run status; unexpected exceptions are best-effort
finalized as ``error`` and re-raised.

Evidence and provenance are server-side invariants: citations must resolve to
chunk ids surfaced in this run, and ``grade_answer`` may only grade an answer
the learner actually wrote in this conversation.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.agent.citations import EvidenceRegistry, validate_final_output
from app.agent.contracts import (
    FALLBACK_MESSAGES,
    MUTATING_TOOLS,
    FinalValidationError,
    ToolContext,
    ToolExecution,
    context_token_budget,
    error_envelope,
    jsonable,
    per_turn_tool_limit,
    safe_error_message,
    usage_tokens,
)
from app.agent.prompts import (
    AGENT_PROMPT_VERSION,
    HISTORY_MESSAGE_CHARS,
    TOOL_FAILURE_NOTE,
    build_initial_messages,
    build_notebook_summary,
    build_repair_message,
    build_system_content,
    history_messages,
    prune_tool_results,
)
from app.agent.registry import (
    ToolRegistry,
    build_default_registry,
    requested_arguments,
)
from app.agent.trace import (
    TraceStore,
    redact,
    run_summary,
    summarize_tool_result,
    truncate_text,
)
from app.config import Settings
from app.errors import InputError, NotFoundError, ServiceError
from app.providers.base import ModelTurn, Provider, ProviderError, ToolCallRequest, ToolDefinition
from app.serializers import message_dict
from app.services import study
from app.services.notebooks import as_uuid, ensure_notebook

MAX_STORED_MESSAGE_CHARS = 500
MAX_MODEL_NAME_CHARS = 200
MAX_RAW_OUTPUT_FOR_REPAIR = 4000
DEFAULT_MAX_MESSAGE_CHARS = 4000


@dataclass(slots=True)
class _RunState:
    """Mutable per-run state owned by one ``run_agent_chat`` call."""

    conn: AsyncConnection
    notebook_id: UUID
    conversation_id: UUID
    run_id: UUID
    provider: Provider
    settings: Settings
    registry: EvidenceRegistry
    trace: TraceStore
    tools: ToolRegistry
    tool_defs: list[ToolDefinition]
    messages: list[dict[str, Any]]
    learner_messages: list[str]
    user_message: dict[str, Any]
    started: float
    model: str = ""
    steps: int = 0
    tool_calls_executed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    repairs_used: int = 0
    consecutive_tool_errors: int = 0
    tool_error_limit_reached: bool = False
    side_effects: list[dict[str, Any]] = field(default_factory=list)
    write_tools_succeeded: list[str] = field(default_factory=list)
    finalized: bool = False


@dataclass(slots=True)
class _ProviderCall:
    """Result of the model call with its bounded retry and timeout handling."""

    turn: ModelTurn | None = None
    latency_ms: int = 0
    budget: tuple[str, str] | None = None
    error: tuple[str, str] | None = None


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _arguments_text(raw: object) -> str:
    if isinstance(raw, str):
        return raw
    try:
        return json.dumps(jsonable(raw), ensure_ascii=False)
    except (TypeError, ValueError):
        return "{}"


def _tool_call_ids(tool_calls: Sequence[ToolCallRequest]) -> list[str]:
    """Stable ids for assistant/tool message pairing (fill missing ids)."""

    ids: list[str] = []
    for position, call in enumerate(tool_calls, start=1):
        raw_id = str(call.id or "").strip()
        ids.append(raw_id or f"call_{position}")
    return ids


def _assistant_tool_message(turn: ModelTurn, call_ids: Sequence[str]) -> dict[str, Any]:
    """OpenAI-format assistant message that requested ``turn.tool_calls``."""

    return {
        "role": "assistant",
        "content": turn.content if turn.content else None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": call.name, "arguments": _arguments_text(call.arguments)},
            }
            for call, call_id in zip(turn.tool_calls, call_ids, strict=True)
        ],
    }


def _over_limit_execution(
    tool_name: str, raw_arguments: object, *, code: str, message: str
) -> ToolExecution:
    """A rejected tool call that is traced but never executed."""

    envelope = error_envelope(code, message)
    error = envelope["error"]
    return ToolExecution(
        tool_name=tool_name,
        ok=False,
        envelope=envelope,
        summary=summarize_tool_result(envelope),
        arguments=requested_arguments(raw_arguments),
        error_code=error["code"],
        error_message=error["message"],
        latency_ms=0,
    )


# ---------------------------------------------------------------------------
# Server-side data helpers
# ---------------------------------------------------------------------------


async def _notebook_summary(conn: AsyncConnection, notebook_id: UUID) -> str:
    """Build the system-prompt notebook summary from server-side read models."""

    cursor = await conn.execute("SELECT title FROM notebooks WHERE id = %s", (notebook_id,))
    row = await cursor.fetchone()
    title = str(row["title"]) if row is not None and row.get("title") else "Notebook"
    sources: list[dict[str, Any]] = []
    progress: dict[str, Any] = {}
    try:
        sources = list(await study.list_sources(conn, notebook_id))
    except ServiceError:
        sources = []
    try:
        progress = await study.get_progress(conn, notebook_id)
    except ServiceError:
        progress = {}
    return build_notebook_summary(notebook_title=title, sources=sources, progress=progress)


async def _resolve_citations(
    conn: AsyncConnection,
    notebook_id: UUID,
    chunk_ids: Sequence[str],
    registry: EvidenceRegistry,
) -> list[dict[str, Any]]:
    """Resolve validated chunk ids into citation dicts (notebook-scoped)."""

    ordered: list[str] = []
    for raw in chunk_ids:
        lowered = str(raw).lower()
        if lowered not in ordered:
            ordered.append(lowered)
    rows: list[dict[str, Any]] = []
    if ordered:
        try:
            rows = list(await study.get_chunk_refs(conn, notebook_id, ordered))
        except ServiceError:
            rows = []
    by_chunk = {str(row.get("chunk_id")).lower(): row for row in rows if isinstance(row, dict)}
    citations: list[dict[str, Any]] = []
    for chunk_id in ordered:
        row = by_chunk.get(chunk_id)
        ref = registry.get(chunk_id)
        evidence_id = f"C{len(citations) + 1}"
        if row is not None:
            text = row.get("text") or ""
            heading = row.get("heading") or ""
            try:
                ordinal = int(row.get("ordinal") or 0)
            except (TypeError, ValueError):
                ordinal = 0
            citations.append(
                {
                    "evidence_id": evidence_id,
                    "chunk_id": str(row.get("chunk_id") or chunk_id),
                    "source_id": str(row.get("source_id") or (ref.source_id if ref else "")),
                    "source_title": row.get("source_title")
                    or (ref.source_title if ref else "Untitled"),
                    "heading": str(heading),
                    "ordinal": ordinal,
                    "snippet": " ".join(str(text).split())[:240],
                }
            )
        elif ref is not None:
            citations.append(
                {
                    "evidence_id": evidence_id,
                    "chunk_id": ref.chunk_id,
                    "source_id": ref.source_id,
                    "source_title": ref.source_title,
                    "heading": ref.heading,
                    "ordinal": ref.ordinal,
                    "snippet": ref.snippet,
                }
            )
    return citations


# ---------------------------------------------------------------------------
# Finalization
# ---------------------------------------------------------------------------


async def _budget_exceeded(state: _RunState, error_code: str, error_message: str) -> dict[str, Any]:
    return await _finalize(
        state,
        status="budget_exceeded",
        result_kind=None,
        answer=FALLBACK_MESSAGES["budget_exceeded"],
        error_code=error_code,
        error_message=error_message,
    )


async def _finalize(
    state: _RunState,
    *,
    status: str,
    result_kind: str | None,
    answer: str,
    citation_ids: Sequence[str] = (),
    error_code: str | None = None,
    error_message: str | None = None,
    pre_steps: Sequence[tuple[str, Mapping[str, Any]]] = (),
) -> dict[str, Any]:
    """Persist the single terminal outcome and return the §6 chat response."""

    settings = state.settings
    resolved: list[dict[str, Any]] = []
    if (
        status == "completed"
        and result_kind in ("grounded_answer", "study_action", "study_status")
        and citation_ids
    ):
        resolved = await _resolve_citations(
            state.conn, state.notebook_id, citation_ids, state.registry
        )
    redacted_answer = redact(answer, settings)
    answer_text = redacted_answer if isinstance(redacted_answer, str) else str(answer)
    safe_error: str | None = None
    if error_message:
        redacted_error = redact(error_message, settings)
        safe_error = truncate_text(
            redacted_error if isinstance(redacted_error, str) else str(redacted_error),
            MAX_STORED_MESSAGE_CHARS,
        )
    latency_ms = max(0, int((time.perf_counter() - state.started) * 1000))
    model_name = (state.model or str(getattr(state.provider, "chat_model", "") or ""))[
        :MAX_MODEL_NAME_CHARS
    ]
    agent_kind = result_kind if status in ("completed", "refused") else None
    insufficient = agent_kind == "insufficient_evidence"
    final_payload: dict[str, Any] = {
        "status": status,
        "result_kind": result_kind,
        "citations": list(citation_ids) if status == "completed" else [],
        "write_tools_succeeded": list(state.write_tools_succeeded),
        "repairs_used": state.repairs_used,
    }
    now = datetime.now(UTC)
    async with state.conn.transaction():
        for kind, payload in pre_steps:
            await state.trace.record_step(kind=kind, payload=dict(payload))
        await state.trace.record_step(kind="final", payload=final_payload)
        cursor = await state.conn.execute(
            """
            UPDATE agent_runs
            SET status = %s, result_kind = %s, model = %s, finished_at = %s,
                step_count = %s, tool_call_count = %s, input_tokens = %s,
                output_tokens = %s, latency_ms = %s, error_code = %s, error_message = %s
            WHERE id = %s
            RETURNING *
            """,
            (
                status,
                result_kind,
                model_name,
                now,
                state.steps,
                state.tool_calls_executed,
                state.input_tokens,
                state.output_tokens,
                latency_ms,
                error_code,
                safe_error,
                state.run_id,
            ),
        )
        run_row = await cursor.fetchone()
        assert run_row is not None
        cursor = await state.conn.execute(
            """
            INSERT INTO messages (
                conversation_id, role, content, citations, insufficient_evidence,
                model, prompt_version, latency_ms, usage, agent_run_id, kind, created_at
            )
            VALUES (%s, 'assistant', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                state.conversation_id,
                answer_text,
                Jsonb(resolved),
                insufficient,
                model_name,
                AGENT_PROMPT_VERSION,
                latency_ms,
                Jsonb({"input_tokens": state.input_tokens, "output_tokens": state.output_tokens}),
                state.run_id,
                agent_kind,
                now,
            ),
        )
        assistant_row = await cursor.fetchone()
        assert assistant_row is not None
        await state.conn.execute(
            "UPDATE conversations SET updated_at = %s WHERE id = %s",
            (now, state.conversation_id),
        )
    await state.conn.commit()
    state.finalized = True
    return {
        "conversation_id": str(state.conversation_id),
        "run_id": str(state.run_id),
        "status": status,
        "result_kind": result_kind,
        "user_message": state.user_message,
        "assistant_message": message_dict(assistant_row),
        "run": run_summary(run_row, settings),
    }


# ---------------------------------------------------------------------------
# Model call with bounded retry + timeout
# ---------------------------------------------------------------------------


async def _call_provider(
    state: _RunState,
    *,
    tool_defs: Sequence[ToolDefinition],
    max_output_tokens: int,
    overall_timeout: float,
    provider_timeout: float,
    context_budget: int,
) -> _ProviderCall:
    """One model turn, retrying once on provider error/timeout within the wall budget."""

    for attempt in (1, 2):
        remaining = overall_timeout - (time.perf_counter() - state.started)
        if remaining <= 0:
            return _ProviderCall(budget=("timeout", "The run exceeded its time budget."))
        call_timeout = min(provider_timeout, remaining)
        pruned = prune_tool_results(state.messages, context_budget)
        call_started = time.perf_counter()
        try:
            turn = await asyncio.wait_for(
                state.provider.complete(pruned, tool_defs, max_output_tokens=max_output_tokens),
                timeout=call_timeout,
            )
        except (ProviderError, TimeoutError) as exc:
            elapsed = time.perf_counter() - state.started
            overall_hit = isinstance(exc, TimeoutError) and call_timeout >= remaining - 1e-9
            if overall_hit or elapsed >= overall_timeout:
                return _ProviderCall(budget=("timeout", "The run exceeded its time budget."))
            if attempt == 1:
                continue
            if isinstance(exc, TimeoutError):
                return _ProviderCall(error=("provider_timeout", "The provider request timed out."))
            return _ProviderCall(
                error=(
                    "provider_error",
                    safe_error_message(exc) or "The provider request failed.",
                )
            )
        measured_ms = max(0, int((time.perf_counter() - call_started) * 1000))
        try:
            reported_ms = int(turn.latency_ms or 0)
        except (TypeError, ValueError):
            reported_ms = 0
        return _ProviderCall(turn=turn, latency_ms=reported_ms if reported_ms > 0 else measured_ms)
    return _ProviderCall(error=("provider_error", "The provider request failed."))


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------


async def _run_loop(state: _RunState) -> dict[str, Any]:
    settings = state.settings
    overall_timeout = float(settings.agent_timeout_seconds)
    provider_timeout = float(settings.agent_provider_timeout_seconds)
    max_steps = int(settings.agent_max_steps)
    max_tool_calls = int(settings.agent_max_tool_calls)
    token_budget = int(settings.agent_token_budget)
    max_output_tokens = int(settings.agent_max_output_tokens)
    per_turn_limit = per_turn_tool_limit(settings)
    max_consecutive_errors = int(settings.agent_max_consecutive_tool_errors)
    max_repairs = int(settings.agent_max_repairs)
    context_budget = context_token_budget(settings)
    tool_ctx = ToolContext(
        conn=state.conn,
        notebook_id=state.notebook_id,
        registry=state.registry,
        provider=state.provider,
        settings=settings,
        run_id=state.run_id,
        conversation_id=state.conversation_id,
        learner_messages=tuple(state.learner_messages),
    )

    while True:
        elapsed = time.perf_counter() - state.started
        if elapsed >= overall_timeout:
            return await _budget_exceeded(state, "timeout", "The run exceeded its time budget.")
        if state.steps >= max_steps:
            return await _budget_exceeded(state, "steps", "The run reached its step limit.")
        if state.input_tokens + state.output_tokens >= token_budget:
            return await _budget_exceeded(
                state, "token_budget", "The run reached its token budget."
            )

        call = await _call_provider(
            state,
            tool_defs=state.tool_defs,
            max_output_tokens=max_output_tokens,
            overall_timeout=overall_timeout,
            provider_timeout=provider_timeout,
            context_budget=context_budget,
        )
        if call.budget is not None:
            return await _budget_exceeded(state, call.budget[0], call.budget[1])
        if call.error is not None or call.turn is None:
            code, message = call.error or ("provider_error", "The provider request failed.")
            return await _finalize(
                state,
                status="error",
                result_kind=None,
                answer=FALLBACK_MESSAGES["error"],
                error_code=code,
                error_message=message,
            )

        turn = call.turn
        state.steps += 1
        turn_input, turn_output = usage_tokens(turn.usage)
        state.input_tokens += turn_input
        state.output_tokens += turn_output
        if isinstance(turn.model, str) and turn.model.strip():
            state.model = turn.model.strip()[:MAX_MODEL_NAME_CHARS]
        tool_calls = tuple(turn.tool_calls or ())
        call_ids = _tool_call_ids(tool_calls)
        step_index = state.trace.allocate_step()
        await state.trace.record_step(
            kind="model",
            step_index=step_index,
            latency_ms=call.latency_ms,
            input_tokens=turn_input,
            output_tokens=turn_output,
            payload={
                "tool_calls": [
                    {"id": call_id, "name": call.name}
                    for call, call_id in zip(tool_calls, call_ids, strict=True)
                ],
                "finish_reason": turn.finish_reason,
                "content_chars": len(turn.content or ""),
            },
        )
        await state.conn.commit()

        # After every await, the wall-clock budget is checked.
        if time.perf_counter() - state.started >= overall_timeout:
            return await _budget_exceeded(state, "timeout", "The run exceeded its time budget.")

        if tool_calls:
            if state.tool_error_limit_reached:
                return await _finalize(
                    state,
                    status="budget_exceeded",
                    result_kind=None,
                    answer=FALLBACK_MESSAGES["budget_exceeded"],
                    error_code="tool_error_limit",
                    error_message="The model kept requesting tools after repeated tool errors.",
                )
            state.messages.append(_assistant_tool_message(turn, call_ids))
            turn_executed = 0
            for position, (tool_call, call_id) in enumerate(
                zip(tool_calls, call_ids, strict=True), start=1
            ):
                executed = False
                if turn_executed >= per_turn_limit:
                    execution = _over_limit_execution(
                        tool_call.name,
                        tool_call.arguments,
                        code="budget_exceeded",
                        message="Too many tool calls in one turn.",
                    )
                elif state.tool_calls_executed >= max_tool_calls:
                    execution = _over_limit_execution(
                        tool_call.name,
                        tool_call.arguments,
                        code="budget_exceeded",
                        message="Tool call limit reached.",
                    )
                else:
                    turn_executed += 1
                    state.tool_calls_executed += 1
                    executed = True
                    execution = await state.tools.execute(
                        name=tool_call.name,
                        raw_arguments=tool_call.arguments,
                        ctx=tool_ctx,
                    )
                state.registry.add_many(execution.evidence)
                if (
                    execution.ok
                    and execution.tool_name in MUTATING_TOOLS
                    and execution.side_effect is not None
                ):
                    state.side_effects.append(jsonable(dict(execution.side_effect)))
                    state.write_tools_succeeded.append(execution.tool_name)
                if executed:
                    if execution.ok:
                        state.consecutive_tool_errors = 0
                    else:
                        state.consecutive_tool_errors += 1

                tool_step_index = state.trace.allocate_step()
                tool_call_id = await state.trace.record_tool_call(
                    step_index=tool_step_index,
                    tool_name=tool_call.name,
                    arguments=execution.arguments,
                    status="ok" if execution.ok else "error",
                    result_summary=execution.summary,
                    error_code=execution.error_code,
                    side_effect=execution.side_effect,
                    latency_ms=execution.latency_ms,
                )
                tool_payload: dict[str, Any] = {
                    "tool": tool_call.name,
                    "ok": execution.ok,
                    "call_index": position,
                }
                if execution.error_code is not None:
                    tool_payload["error_code"] = execution.error_code
                if execution.error_message:
                    tool_payload["error_message"] = execution.error_message
                await state.trace.record_step(
                    kind="tool",
                    step_index=tool_step_index,
                    tool_call_id=tool_call_id,
                    latency_ms=execution.latency_ms,
                    payload=tool_payload,
                )
                await state.conn.commit()
                state.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": json.dumps(execution.envelope, ensure_ascii=False),
                    }
                )
                if (
                    executed
                    and not execution.ok
                    and state.consecutive_tool_errors >= max_consecutive_errors
                    and not state.tool_error_limit_reached
                ):
                    state.tool_error_limit_reached = True
                    state.messages.append({"role": "user", "content": TOOL_FAILURE_NOTE})
                if time.perf_counter() - state.started >= overall_timeout:
                    return await _budget_exceeded(
                        state, "timeout", "The run exceeded its time budget."
                    )
            continue

        # No tool calls: this turn is a final-answer candidate.
        try:
            validated = validate_final_output(
                turn.content, state.registry, state.side_effects, settings
            )
        except FinalValidationError as exc:
            errors = list(exc.errors)
            exhausted = state.repairs_used >= max_repairs
            repair_attempt = state.repairs_used if exhausted else state.repairs_used + 1
            raw_text = (turn.content or "").strip()
            validation_payload: dict[str, Any] = {
                "errors": errors,
                "repair_attempt": repair_attempt,
                "raw_output_chars": len(raw_text),
            }
            if exhausted:
                return await _finalize(
                    state,
                    status="invalid_output",
                    result_kind=None,
                    answer=FALLBACK_MESSAGES["invalid_output"],
                    error_code="invalid_output",
                    error_message="; ".join(errors) or "Final output was invalid.",
                    pre_steps=[("validation", validation_payload)],
                )
            state.repairs_used = repair_attempt
            await state.trace.record_step(kind="validation", payload=validation_payload)
            await state.conn.commit()
            if raw_text:
                state.messages.append(
                    {
                        "role": "assistant",
                        "content": truncate_text(raw_text, MAX_RAW_OUTPUT_FOR_REPAIR),
                    }
                )
            state.messages.append({"role": "user", "content": build_repair_message(errors)})
            continue

        status = "refused" if validated.kind == "insufficient_evidence" else "completed"
        return await _finalize(
            state,
            status=status,
            result_kind=validated.kind,
            answer=validated.answer,
            citation_ids=validated.citation_ids,
        )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def run_agent_chat(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    *,
    message: str,
    conversation_id: str | UUID | None,
    provider: Provider,
    settings: Settings,
) -> dict[str, Any]:
    """Run one bounded study-assistant turn and return the §6 chat response.

    Raises ``NotFoundError`` for an unknown notebook/conversation or a
    conversation from another notebook, and ``InputError`` for an empty or
    over-long message. All model/tool/validation outcomes are persisted as an
    assistant message plus a terminal run and returned in the response.
    """

    started = time.perf_counter()
    notebook_uuid = await ensure_notebook(conn, notebook_id)
    if not isinstance(message, str):
        raise InputError("Message must be a string.")
    stripped = message.strip()
    max_message_chars = int(
        getattr(settings, "agent_max_message_chars", 0) or DEFAULT_MAX_MESSAGE_CHARS
    )
    if not stripped:
        raise InputError("Message must not be empty.")
    if len(stripped) > max_message_chars:
        raise InputError(f"Message must be at most {max_message_chars} characters.")

    conversation_uuid: UUID | None = None
    if conversation_id is not None:
        try:
            candidate = as_uuid(conversation_id)
        except (TypeError, ValueError, AttributeError):
            raise NotFoundError("Conversation not found.") from None
        cursor = await conn.execute(
            "SELECT id, notebook_id FROM conversations WHERE id = %s", (candidate,)
        )
        row = await cursor.fetchone()
        if row is None or as_uuid(row["notebook_id"]) != notebook_uuid:
            raise NotFoundError("Conversation not found.")
        conversation_uuid = candidate

    history_rows: list[dict[str, Any]] = []
    if conversation_uuid is not None:
        cursor = await conn.execute(
            """
            SELECT role, content
            FROM messages
            WHERE conversation_id = %s AND role IN ('user', 'assistant')
            ORDER BY seq ASC, id ASC
            """,
            (conversation_uuid,),
        )
        history_rows = [dict(row) for row in await cursor.fetchall()]
    history_limit = int(getattr(settings, "agent_history_messages", 12) or 0)
    # Provenance uses pre-redaction, pre-truncation text; the model sees the
    # redacted, bounded history.
    history_raw = history_messages(
        history_rows, limit=history_limit, max_chars=HISTORY_MESSAGE_CHARS
    )
    redacted_rows = [
        {"role": row["role"], "content": redact(row["content"], settings)} for row in history_rows
    ]
    history_send = history_messages(
        redacted_rows, limit=history_limit, max_chars=HISTORY_MESSAGE_CHARS
    )
    learner_messages = [item["content"] for item in history_raw if item["role"] == "user"]
    learner_messages.append(stripped)

    summary = await _notebook_summary(conn, notebook_uuid)
    system_content = build_system_content(summary)
    redacted_user = redact(stripped, settings)
    user_content = redacted_user if isinstance(redacted_user, str) else stripped
    messages = build_initial_messages(
        system_content=system_content, history=history_send, user_content=user_content
    )

    run_id = uuid4()
    now = datetime.now(UTC)
    title_candidate = " ".join(stripped.split())[:80] or "New conversation"
    title_redacted = redact(title_candidate, settings)
    title = (
        title_redacted
        if isinstance(title_redacted, str) and title_redacted.strip()
        else "New conversation"
    )
    provider_model = str(getattr(provider, "chat_model", "") or "")[:MAX_MODEL_NAME_CHARS]

    async with conn.transaction():
        if conversation_uuid is None:
            cursor = await conn.execute(
                """
                INSERT INTO conversations (notebook_id, title, created_at, updated_at)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (notebook_uuid, title, now, now),
            )
            row = await cursor.fetchone()
            assert row is not None
            conversation_uuid = as_uuid(row["id"])
        assert conversation_uuid is not None
        await conn.execute(
            """
            INSERT INTO agent_runs (
                id, notebook_id, conversation_id, status, model,
                prompt_version, started_at, created_at
            )
            VALUES (%s, %s, %s, 'running', %s, %s, %s, %s)
            """,
            (
                run_id,
                notebook_uuid,
                conversation_uuid,
                provider_model,
                AGENT_PROMPT_VERSION,
                now,
                now,
            ),
        )
        cursor = await conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content, agent_run_id, created_at)
            VALUES (%s, 'user', %s, %s, %s)
            RETURNING *
            """,
            (conversation_uuid, user_content, run_id, now),
        )
        user_row = await cursor.fetchone()
        assert user_row is not None
        await conn.execute(
            "UPDATE conversations SET updated_at = %s WHERE id = %s",
            (now, conversation_uuid),
        )
    await conn.commit()

    registry = EvidenceRegistry()
    trace = TraceStore(conn, run_id, settings)
    tools = build_default_registry()
    state = _RunState(
        conn=conn,
        notebook_id=notebook_uuid,
        conversation_id=conversation_uuid,
        run_id=run_id,
        provider=provider,
        settings=settings,
        registry=registry,
        trace=trace,
        tools=tools,
        tool_defs=tools.definitions(),
        messages=messages,
        learner_messages=learner_messages,
        user_message=message_dict(user_row),
        started=started,
        model=provider_model,
    )
    try:
        return await _run_loop(state)
    except Exception as exc:
        # Unexpected failure: best-effort persist an error outcome, then re-raise
        # so the API returns a 500 instead of pretending the run succeeded.
        if not state.finalized:
            try:
                await conn.rollback()
            except Exception:
                pass
            try:
                await _finalize(
                    state,
                    status="error",
                    result_kind=None,
                    answer=FALLBACK_MESSAGES["error"],
                    error_code="internal_error",
                    error_message=safe_error_message(exc) or "The run failed unexpectedly.",
                )
            except Exception:
                pass
        raise
