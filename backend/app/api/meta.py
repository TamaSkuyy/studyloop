"""Capability metadata: version, provider, and retrieval defaults."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app import __version__
from app.api.deps import get_app_settings, get_provider
from app.config import Settings
from app.providers.base import Provider
from app.rag.prompt import PROMPT_VERSION

router = APIRouter(prefix="/api", tags=["meta"])

SettingsDep = Annotated[Settings, Depends(get_app_settings)]
ProviderDep = Annotated[Provider, Depends(get_provider)]


@router.get("/meta")
async def meta(settings: SettingsDep, provider: ProviderDep) -> dict[str, object]:
    dimensions = provider.embedding_dimensions or settings.embedding_dimensions or 0
    return {
        "version": __version__,
        "provider": {
            "name": provider.name,
            "chat_model": provider.chat_model,
            "embedding_model": provider.embedding_model,
            "embedding_dimensions": dimensions,
        },
        "retrieval": {
            "mode": "hybrid",
            "vector_k": settings.vector_k,
            "lexical_k": settings.lexical_k,
            "rrf_k": settings.rrf_k,
            "evidence_k": settings.evidence_k,
        },
        "prompt_version": PROMPT_VERSION,
        "auth": {"enabled": settings.auth_enabled},
    }
