"""Provider adapter types shared by the demo and OpenAI-compatible providers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class ChatResult:
    content: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: int = 0


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    dimensions: int
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: int = 0


class ProviderError(RuntimeError):
    """A provider call failed. Messages are safe to show to the user."""


class Provider(Protocol):
    """Minimal async boundary used by ingestion, chat, and evals."""

    name: str
    chat_model: str
    embedding_model: str
    embedding_dimensions: int

    async def chat(self, messages: Sequence[ChatMessage]) -> ChatResult: ...

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult: ...

    async def aclose(self) -> None: ...
