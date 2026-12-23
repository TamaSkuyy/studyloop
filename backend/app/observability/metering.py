"""Provider wrapper that records every provider call in ``provider_calls``.

Only providers built by ``create_app`` are wrapped; test dependency overrides
bypass metering by design. Recording is best-effort on a short-lived dedicated
connection: if the insert fails we log a structured error and let the provider
call succeed, while daily budget checks stay fail-closed on the same ledger.

Agent runs also store their own token totals in ``agent_runs``; the dashboard
shows the provider ledger and agent runs as separate sections so the two are
never double-counted.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping, Sequence
from typing import Any

from app.config import Settings
from app.observability.context import current_endpoint, current_notebook_id, current_request_id
from app.observability.events import insert_provider_call
from app.observability.logging import log_event
from app.observability.redaction import sanitize_exception
from app.providers.base import (
    ChatMessage,
    ChatResult,
    EmbeddingResult,
    ModelTurn,
    Provider,
    ToolDefinition,
)
from app.services.study import estimate_cost_usd

_METHODS = ("chat", "embed", "complete")


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _chat_tokens(usage: Mapping[str, Any] | None) -> tuple[int, int, int]:
    """Map provider usage (either naming style) to input/output/total."""
    usage = usage or {}
    input_tokens = _int(
        usage.get("input_tokens")
        if usage.get("input_tokens") is not None
        else usage.get("prompt_tokens")
    )
    output_tokens = _int(
        usage.get("output_tokens")
        if usage.get("output_tokens") is not None
        else usage.get("completion_tokens")
    )
    if usage.get("total_tokens") is not None:
        total_tokens = _int(usage.get("total_tokens"))
    else:
        total_tokens = input_tokens + output_tokens
    return input_tokens, output_tokens, total_tokens


def _embedding_tokens(usage: Mapping[str, Any] | None) -> tuple[int, int, int]:
    """Embeddings bill input only; output is always zero."""
    usage = usage or {}
    raw_input = usage.get("prompt_tokens")
    if raw_input is None:
        raw_input = usage.get("input_tokens")
    input_tokens = _int(raw_input)
    output_tokens = 0
    total_tokens = (
        _int(usage.get("total_tokens")) if usage.get("total_tokens") is not None else input_tokens
    )
    return input_tokens, output_tokens, total_tokens


def _error_code(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return "TimeoutError"
    return type(exc).__name__


def _elapsed_ms(started: float) -> int:
    return int(round((time.perf_counter() - started) * 1000))


class MeteredProvider:
    """Wrap a :class:`Provider` and record each ``chat``/``embed``/``complete``.

    Implements the full provider + agent model-adapter surface used by the API
    so it can be stored as ``app.state.provider`` and passed through unchanged.
    """

    def __init__(self, provider: Provider, settings: Settings) -> None:
        self._provider = provider
        self._settings = settings

    # -- forwarded attributes -------------------------------------------------
    @property
    def name(self) -> str:
        return self._provider.name

    @property
    def chat_model(self) -> str:
        return self._provider.chat_model

    @property
    def embedding_model(self) -> str:
        return self._provider.embedding_model

    @property
    def embedding_dimensions(self) -> int:
        return self._provider.embedding_dimensions

    async def aclose(self) -> None:
        await self._provider.aclose()

    # -- metered calls ---------------------------------------------------------
    async def chat(self, messages: Sequence[ChatMessage]) -> ChatResult:
        started = time.perf_counter()
        try:
            result = await self._provider.chat(messages)
        except (Exception, asyncio.CancelledError) as exc:
            await self._safe_record(
                method="chat",
                model=self.chat_model,
                usage=None,
                latency_ms=_elapsed_ms(started),
                status="error",
                error_code=_error_code(exc),
            )
            raise
        await self._safe_record(
            method="chat",
            model=result.model or self.chat_model,
            usage=result.usage,
            latency_ms=_elapsed_ms(started),
            status="ok",
        )
        return result

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        started = time.perf_counter()
        try:
            result = await self._provider.embed(texts)
        except (Exception, asyncio.CancelledError) as exc:
            await self._safe_record(
                method="embed",
                model=self.embedding_model,
                usage=None,
                latency_ms=_elapsed_ms(started),
                status="error",
                error_code=_error_code(exc),
                embedding=True,
            )
            raise
        await self._safe_record(
            method="embed",
            model=result.model or self.embedding_model,
            usage=result.usage,
            latency_ms=_elapsed_ms(started),
            status="ok",
            embedding=True,
        )
        return result

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[ToolDefinition],
        *,
        max_output_tokens: int | None = None,
    ) -> ModelTurn:
        started = time.perf_counter()
        try:
            result = await self._provider.complete(  # type: ignore[attr-defined]
                messages, tools, max_output_tokens=max_output_tokens
            )
        except (Exception, asyncio.CancelledError) as exc:
            await self._safe_record(
                method="complete",
                model=self.chat_model,
                usage=None,
                latency_ms=_elapsed_ms(started),
                status="error",
                error_code=_error_code(exc),
            )
            raise
        await self._safe_record(
            method="complete",
            model=result.model or self.chat_model,
            usage=result.usage,
            latency_ms=_elapsed_ms(started),
            status="ok",
        )
        return result

    # -- recording -------------------------------------------------------------
    async def _safe_record(
        self,
        *,
        method: str,
        model: str,
        usage: Mapping[str, Any] | None,
        latency_ms: int,
        status: str,
        error_code: str | None = None,
        embedding: bool = False,
    ) -> None:
        """Record one provider call; log and swallow any failure."""
        try:
            if embedding:
                input_tokens, output_tokens, total_tokens = _embedding_tokens(usage)
            else:
                input_tokens, output_tokens, total_tokens = _chat_tokens(usage)
            cost_usd = estimate_cost_usd(
                {"input_tokens": input_tokens, "output_tokens": output_tokens},
                self._settings,
            )
            row: dict[str, Any] = {
                "request_id": current_request_id(),
                "endpoint": current_endpoint() or "unknown",
                "notebook_id": current_notebook_id(),
                "provider": self.name,
                "method": method,
                "model": model or "",
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
                "cost_usd": cost_usd,
                "latency_ms": latency_ms,
                "status": status,
                "error_code": error_code,
            }
            await insert_provider_call(self._settings, row)
        except Exception as exc:  # noqa: BLE001 - metering must never break a provider call
            log_event(
                "metering_error",
                level="error",
                request_id=current_request_id(),
                provider=self.name,
                method=method,
                error_type=type(exc).__name__,
                message=sanitize_exception(exc, self._settings),
            )
