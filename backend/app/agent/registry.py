"""Tool registry: model definitions, argument validation, execution, error mapping.

The registry is the only path from a model tool call to a service. It enforces
the wrapped tool-message envelope (``{"ok": true, "result": ...}`` /
``{"ok": false, "error": {"code", "message"}}``), validates arguments with
pydantic (``extra="forbid"``), maps known domain errors to safe tool codes, and
turns every execution into a ``ToolExecution`` the runner can trace.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError

from app.agent.contracts import (
    MAX_TOOL_ARGUMENT_CHARS,
    ToolContext,
    ToolError,
    ToolExecution,
    ToolSpec,
    error_envelope,
    jsonable,
    safe_error_message,
    success_envelope,
)
from app.agent.trace import summarize_tool_result
from app.errors import (
    ConflictError,
    GroundedAnswerError,
    InputError,
    NoSourcesError,
    NotFoundError,
    NotReadyError,
    PayloadTooLargeError,
    ProviderFailure,
    ServiceError,
)


def parse_arguments(raw: object) -> tuple[dict[str, Any], str | None]:
    """Parse tool-call arguments into a dict, or return a safe error message.

    Accepts a JSON object string, an already-parsed dict, or empty/None. Raw
    argument text over ``MAX_TOOL_ARGUMENT_CHARS`` is rejected before parsing.
    """

    if raw is None:
        return {}, None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}, None
        if len(text) > MAX_TOOL_ARGUMENT_CHARS:
            return {}, "Tool arguments are too large."
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return {}, "Tool arguments were not valid JSON."
    elif isinstance(raw, dict):
        parsed = raw
        try:
            serialized = json.dumps(parsed, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return {}, "Tool arguments were not valid JSON."
        if len(serialized) > MAX_TOOL_ARGUMENT_CHARS:
            return {}, "Tool arguments are too large."
    else:
        return {}, "Tool arguments must be a JSON object."
    if not isinstance(parsed, dict):
        return {}, "Tool arguments must be a JSON object."
    return parsed, None


def requested_arguments(raw: object) -> dict[str, Any]:
    """Best-effort arguments dict for trace rows of rejected tool calls."""

    parsed, error = parse_arguments(raw)
    if error is not None:
        return {}
    return jsonable(parsed)


def validation_error_message(exc: ValidationError) -> str:
    """One-line human/model-readable summary of pydantic argument errors."""

    parts: list[str] = []
    for error in exc.errors()[:5]:
        location = ".".join(
            str(part) for part in error.get("loc", ()) if isinstance(part, (str, int))
        )
        parts.append(f"{location or 'arguments'}: {error.get('msg', 'invalid')}")
    message = "; ".join(parts)[:400]
    return message or "Invalid tool arguments."


def classify_error(exc: BaseException) -> tuple[str, str]:
    """Map a domain exception to a safe ``(code, message)`` tool error pair."""

    if isinstance(exc, ToolError):
        return exc.code, exc.message
    if isinstance(exc, PayloadTooLargeError):
        return "too_large", safe_error_message(exc)
    if isinstance(exc, NoSourcesError):
        return "not_ready", safe_error_message(exc)
    if isinstance(exc, NotFoundError):
        return "not_found", safe_error_message(exc)
    if isinstance(exc, NotReadyError):
        return "not_ready", safe_error_message(exc)
    if isinstance(exc, ConflictError):
        return "conflict", safe_error_message(exc)
    if isinstance(exc, InputError):
        return "invalid_arguments", safe_error_message(exc)
    if isinstance(exc, (ProviderFailure, GroundedAnswerError)):
        return "internal_error", safe_error_message(exc) or "The tool failed."
    if isinstance(exc, ServiceError):
        return "internal_error", "The tool failed."
    return "internal_error", "The tool failed."


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _rejected(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    code: str,
    message: str,
    latency_ms: int,
) -> ToolExecution:
    envelope = error_envelope(code, message)
    error = envelope["error"]
    return ToolExecution(
        tool_name=tool_name,
        ok=False,
        envelope=envelope,
        summary=summarize_tool_result(envelope),
        arguments=arguments,
        error_code=error["code"],
        error_message=error["message"],
        latency_ms=latency_ms,
    )


class ToolRegistry:
    """Ordered set of tools available to one run."""

    def __init__(self, specs: Sequence[ToolSpec]) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            if spec.name in self._specs:
                raise ValueError(f"Duplicate tool name: {spec.name}")
            self._specs[spec.name] = spec

    def __len__(self) -> int:
        return len(self._specs)

    def names(self) -> tuple[str, ...]:
        return tuple(self._specs)

    def specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def definitions(self) -> list[Any]:
        """Provider-bound tool definitions in registry order."""

        from app.providers.base import ToolDefinition

        return [
            ToolDefinition(
                name=spec.name, description=spec.description, parameters=spec.parameters()
            )
            for spec in self._specs.values()
        ]

    async def execute(
        self,
        *,
        name: str,
        raw_arguments: object,
        ctx: ToolContext,
    ) -> ToolExecution:
        """Validate arguments and run one tool call; never raises for tool errors."""

        started = time.perf_counter()
        arguments, parse_error = parse_arguments(raw_arguments)
        if parse_error is not None:
            return _rejected(
                tool_name=name,
                arguments={},
                code="invalid_arguments",
                message=parse_error,
                latency_ms=_elapsed_ms(started),
            )
        spec = self._specs.get(name)
        if spec is None:
            return _rejected(
                tool_name=name,
                arguments=arguments,
                code="invalid_arguments",
                message="Unknown tool.",
                latency_ms=_elapsed_ms(started),
            )
        try:
            parsed = spec.arguments_model.model_validate(arguments)
        except ValidationError as exc:
            return _rejected(
                tool_name=name,
                arguments=arguments,
                code="invalid_arguments",
                message=validation_error_message(exc),
                latency_ms=_elapsed_ms(started),
            )
        safe_arguments = parsed.model_dump(mode="json")
        try:
            outcome = await spec.handler(ctx, parsed)
        except Exception as exc:  # noqa: BLE001 - every tool failure maps to a safe envelope
            code, message = classify_error(exc)
            return _rejected(
                tool_name=name,
                arguments=safe_arguments,
                code=code,
                message=message,
                latency_ms=_elapsed_ms(started),
            )
        result = jsonable(outcome.result)
        return ToolExecution(
            tool_name=name,
            ok=True,
            envelope=success_envelope(result),
            summary=summarize_tool_result(result),
            arguments=safe_arguments,
            evidence=list(outcome.evidence),
            side_effect=jsonable(outcome.side_effect) if outcome.side_effect else None,
            latency_ms=_elapsed_ms(started),
        )


def build_default_registry() -> ToolRegistry:
    """The nine-tool study toolset from spec §8.2."""

    from app.agent.tools import build_tools

    return ToolRegistry(build_tools())
