"""OpenAI-compatible provider (BYOK) for chat completions and embeddings."""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx

from app.providers.base import (
    ChatMessage,
    ChatResult,
    EmbeddingResult,
    ModelTurn,
    ProviderError,
    ToolCallRequest,
    ToolDefinition,
)

RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})
DEFAULT_CHAT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_EMBEDDING_BASE_URL = "https://api.openai.com/v1"
MAX_EMBEDDING_BATCH = 64
MAX_ERROR_DETAIL = 200


def _sanitize_detail(text: str, api_key: str | None) -> str:
    cleaned = " ".join(text.split())
    if api_key:
        cleaned = cleaned.replace(api_key, "[redacted]")
    if len(cleaned) > MAX_ERROR_DETAIL:
        cleaned = cleaned[:MAX_ERROR_DETAIL].rstrip() + "…"
    return cleaned


def _error_detail(response: httpx.Response, api_key: str | None) -> str:
    try:
        payload = response.json()
    except ValueError:
        return _sanitize_detail(response.text, api_key)
    detail: object = payload
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            detail = error.get("message", error)
        elif "detail" in payload:
            detail = payload["detail"]
    if not isinstance(detail, str):
        return ""
    return _sanitize_detail(detail, api_key)


def _clean_usage(raw: object) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    usage: dict[str, int] = {}
    for key in (
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "input_tokens",
        "output_tokens",
    ):
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            usage[key] = value
    return usage


def _usage_from_response(raw: object) -> dict[str, int]:
    """Map provider usage names to the agent loop's input/output token fields."""

    cleaned = _clean_usage(raw)
    usage: dict[str, int] = {}
    input_tokens = cleaned.get("input_tokens", cleaned.get("prompt_tokens"))
    output_tokens = cleaned.get("output_tokens", cleaned.get("completion_tokens"))
    if input_tokens is not None:
        usage["input_tokens"] = input_tokens
    if output_tokens is not None:
        usage["output_tokens"] = output_tokens
    total_tokens = cleaned.get("total_tokens")
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens
    if total_tokens is not None:
        usage["total_tokens"] = total_tokens
    return usage


def _parse_tool_calls(raw: object) -> tuple[ToolCallRequest, ...]:
    """Parse OpenAI ``message.tool_calls`` into provider-neutral tool requests.

    ``arguments`` stays a JSON string: valid JSON text is passed through as the
    provider sent it, and malformed text is kept raw so tool-argument
    validation can report ``invalid_arguments`` instead of the provider layer
    silently dropping the call.
    """

    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ProviderError("Chat provider returned an unexpected response shape.")
    calls: list[ToolCallRequest] = []
    for index, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            raise ProviderError("Chat provider returned an unexpected response shape.")
        function = entry.get("function")
        if not isinstance(function, dict):
            raise ProviderError("Chat provider returned an unexpected response shape.")
        name = function.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ProviderError("Chat provider returned an unexpected response shape.")
        raw_id = entry.get("id")
        call_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else f"call_{index}"
        arguments = function.get("arguments")
        if arguments is None:
            arguments_text = "{}"
        elif isinstance(arguments, str):
            arguments_text = arguments
        elif isinstance(arguments, dict):
            arguments_text = json.dumps(arguments, ensure_ascii=False)
        else:
            raise ProviderError("Chat provider returned an unexpected response shape.")
        calls.append(ToolCallRequest(id=call_id, name=name.strip(), arguments=arguments_text))
    return tuple(calls)


def _clean_base_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    if not cleaned.lower().startswith(("http://", "https://")):
        raise ProviderError("Provider base URL must start with http:// or https://.")
    return cleaned


class OpenAICompatibleProvider:
    """Calls OpenAI-compatible chat-completions and embeddings endpoints."""

    name = "openai"

    def __init__(
        self,
        *,
        chat_base_url: str = DEFAULT_CHAT_BASE_URL,
        chat_api_key: str | None,
        chat_model: str,
        embedding_base_url: str = DEFAULT_EMBEDDING_BASE_URL,
        embedding_api_key: str | None,
        embedding_model: str,
        embedding_dimensions: int | None = None,
        timeout: float = 60.0,
        max_retries: int = 2,
        backoff_base: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.chat_model = chat_model
        self.embedding_model = embedding_model
        self.embedding_dimensions = embedding_dimensions or 0
        self._chat_url = _clean_base_url(chat_base_url) + "/chat/completions"
        self._embedding_url = _clean_base_url(embedding_base_url) + "/embeddings"
        self._chat_api_key = chat_api_key
        self._embedding_api_key = embedding_api_key
        self._max_retries = max(0, max_retries)
        self._backoff_base = backoff_base
        self._sleep = sleep or asyncio.sleep
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post_json(
        self,
        url: str,
        api_key: str | None,
        payload: dict[str, object],
        label: str,
    ) -> object:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        last_error = f"{label} request failed."
        for attempt in range(self._max_retries + 1):
            response: httpx.Response | None = None
            try:
                response = await self._client.post(url, json=payload, headers=headers)
            except httpx.TimeoutException:
                last_error = f"{label} timed out."
            except httpx.HTTPError as exc:
                last_error = f"{label} request failed ({type(exc).__name__})."
            if response is not None:
                if response.status_code < 400:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise ProviderError(f"{label} returned invalid JSON.") from exc
                detail = _error_detail(response, api_key)
                if response.status_code not in RETRYABLE_STATUS:
                    message = f"{label} failed (HTTP {response.status_code})"
                    if detail:
                        message += f": {detail}"
                    raise ProviderError(message + ".")
                last_error = f"{label} failed (HTTP {response.status_code})."
            if attempt < self._max_retries:
                await self._sleep(self._backoff_base * (2**attempt))
        raise ProviderError(last_error)

    async def chat(self, messages: Sequence[ChatMessage]) -> ChatResult:
        started = time.perf_counter()
        payload: dict[str, object] = {
            "model": self.chat_model,
            "messages": [
                {"role": message.role, "content": message.content} for message in messages
            ],
            "temperature": 0,
            "stream": False,
        }
        data = await self._post_json(self._chat_url, self._chat_api_key, payload, "Chat provider")
        content: object = None
        if isinstance(data, dict):
            choices = data.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                message = choices[0].get("message")
                if isinstance(message, dict):
                    content = message.get("content")
        if not isinstance(content, str):
            raise ProviderError("Chat provider returned an unexpected response shape.")
        model = (
            str(data.get("model") or self.chat_model) if isinstance(data, dict) else self.chat_model
        )
        usage = _clean_usage(data.get("usage") if isinstance(data, dict) else None)
        latency_ms = int((time.perf_counter() - started) * 1000)
        return ChatResult(content=content, model=model, usage=usage, latency_ms=latency_ms)

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[ToolDefinition],
        *,
        max_output_tokens: int | None = None,
    ) -> ModelTurn:
        """Run one tool-capable model turn against ``/chat/completions``."""

        started = time.perf_counter()
        payload: dict[str, object] = {
            "model": self.chat_model,
            "messages": list(messages),
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in tools
            ]
            payload["tool_choice"] = "auto"
        if max_output_tokens is not None:
            payload["max_tokens"] = max_output_tokens
        payload["temperature"] = 0
        data = await self._post_json(self._chat_url, self._chat_api_key, payload, "Chat provider")
        if not isinstance(data, dict):
            raise ProviderError("Chat provider returned an unexpected response shape.")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ProviderError("Chat provider returned an unexpected response shape.")
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, dict):
            raise ProviderError("Chat provider returned an unexpected response shape.")
        content = message.get("content")
        if content is not None and not isinstance(content, str):
            raise ProviderError("Chat provider returned an unexpected response shape.")
        tool_calls = _parse_tool_calls(message.get("tool_calls"))
        finish_reason = choice.get("finish_reason")
        model_value = data.get("model")
        model = model_value if isinstance(model_value, str) and model_value else self.chat_model
        latency_ms = int((time.perf_counter() - started) * 1000)
        return ModelTurn(
            content=content,
            tool_calls=tool_calls,
            model=model,
            usage=_usage_from_response(data.get("usage")),
            latency_ms=latency_ms,
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
        )

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        started = time.perf_counter()
        if not texts:
            return EmbeddingResult(
                vectors=[],
                model=self.embedding_model,
                dimensions=self.embedding_dimensions,
                usage={},
                latency_ms=0,
            )
        vectors: list[list[float]] = []
        usage_totals: dict[str, int] = {}
        expected_dimensions = self.embedding_dimensions or None
        for start in range(0, len(texts), MAX_EMBEDDING_BATCH):
            batch = list(texts[start : start + MAX_EMBEDDING_BATCH])
            payload: dict[str, object] = {"model": self.embedding_model, "input": batch}
            data = await self._post_json(
                self._embedding_url,
                self._embedding_api_key,
                payload,
                "Embedding provider",
            )
            items: object = None
            if isinstance(data, dict):
                raw_items = data.get("data")
                if isinstance(raw_items, list):
                    try:
                        items = sorted(
                            raw_items,
                            key=lambda item: item.get("index", 0) if isinstance(item, dict) else 0,
                        )
                    except TypeError:
                        items = None
            if not isinstance(items, list) or len(items) != len(batch):
                raise ProviderError("Embedding provider returned an unexpected response shape.")
            batch_vectors: list[list[float]] = []
            for item in items:
                raw_embedding = item.get("embedding") if isinstance(item, dict) else None
                if not isinstance(raw_embedding, list):
                    raise ProviderError("Embedding provider returned an unexpected response shape.")
                try:
                    vector = [float(value) for value in raw_embedding]
                except (TypeError, ValueError) as exc:
                    raise ProviderError("Embedding provider returned non-numeric vectors.") from exc
                if not vector or not all(math.isfinite(value) for value in vector):
                    raise ProviderError("Embedding provider returned an invalid vector.")
                batch_vectors.append(vector)
            dimensions = {len(vector) for vector in batch_vectors}
            if len(dimensions) != 1:
                raise ProviderError("Embedding provider returned inconsistent dimensions.")
            batch_dimensions = dimensions.pop()
            if expected_dimensions is not None and batch_dimensions != expected_dimensions:
                raise ProviderError(
                    "Embedding dimension mismatch: configured "
                    f"{expected_dimensions}, provider returned {batch_dimensions}."
                )
            expected_dimensions = batch_dimensions
            vectors.extend(batch_vectors)
            raw_usage = data.get("usage") if isinstance(data, dict) else None
            for key, value in _clean_usage(raw_usage).items():
                usage_totals[key] = usage_totals.get(key, 0) + value
        dimensions = len(vectors[0])
        if self.embedding_dimensions == 0:
            self.embedding_dimensions = dimensions
        latency_ms = int((time.perf_counter() - started) * 1000)
        return EmbeddingResult(
            vectors=vectors,
            model=self.embedding_model,
            dimensions=dimensions,
            usage=usage_totals,
            latency_ms=latency_ms,
        )
