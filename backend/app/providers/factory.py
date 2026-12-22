"""Select and configure the provider adapter from settings.

No key is ever logged or placed in an error message.
"""

from __future__ import annotations

from app.config import Settings, secret_value
from app.providers.base import Provider
from app.providers.demo import DEFAULT_DIMENSIONS, DemoProvider
from app.providers.openai_compatible import (
    DEFAULT_CHAT_BASE_URL,
    DEFAULT_EMBEDDING_BASE_URL,
    OpenAICompatibleProvider,
)


class ProviderConfigError(RuntimeError):
    """The live provider configuration is incomplete or invalid."""


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _live_intent(settings: Settings) -> bool:
    values: tuple[str | None, ...] = (
        _clean(settings.llm_base_url),
        secret_value(settings.llm_api_key),
        _clean(settings.llm_model),
        _clean(settings.embedding_base_url),
        secret_value(settings.embedding_api_key),
        _clean(settings.embedding_model),
    )
    return any(value is not None for value in values)


def provider_mode(settings: Settings) -> str:
    choice = (settings.llm_provider or "auto").strip().lower()
    if choice not in {"auto", "demo", "openai"}:
        raise ProviderConfigError("LLM_PROVIDER must be one of: auto, demo, openai.")
    if choice == "demo":
        return "demo"
    if choice == "openai":
        return "openai"
    return "openai" if _live_intent(settings) else "demo"


def build_provider(settings: Settings) -> Provider:
    if provider_mode(settings) == "demo":
        return DemoProvider(dimensions=settings.embedding_dimensions or DEFAULT_DIMENSIONS)

    llm_model = _clean(settings.llm_model)
    embedding_model = _clean(settings.embedding_model)
    missing = [
        name
        for name, value in (("LLM_MODEL", llm_model), ("EMBEDDING_MODEL", embedding_model))
        if value is None
    ]
    if missing:
        raise ProviderConfigError(
            "Live provider requested but missing: "
            + ", ".join(missing)
            + ". Set them in .env, or set LLM_PROVIDER=demo."
        )
    assert llm_model is not None and embedding_model is not None
    chat_base = _clean(settings.llm_base_url) or DEFAULT_CHAT_BASE_URL
    embedding_base = (
        _clean(settings.embedding_base_url)
        or _clean(settings.llm_base_url)
        or DEFAULT_EMBEDDING_BASE_URL
    )
    llm_key = secret_value(settings.llm_api_key)
    embedding_key = secret_value(settings.embedding_api_key) or llm_key
    try:
        return OpenAICompatibleProvider(
            chat_base_url=chat_base,
            chat_api_key=llm_key,
            chat_model=llm_model,
            embedding_base_url=embedding_base,
            embedding_api_key=embedding_key,
            embedding_model=embedding_model,
            embedding_dimensions=settings.embedding_dimensions,
        )
    except Exception as exc:  # pragma: no cover - defensive: httpx/client setup errors
        if isinstance(exc, ProviderConfigError):
            raise
        raise ProviderConfigError(
            f"Could not configure the live provider: {type(exc).__name__}"
        ) from exc
