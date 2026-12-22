"""Runtime configuration, read from the environment and the repo-root .env."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application settings.

    Environment variables take precedence over values in ``.env``. Unknown keys
    are ignored so the same ``.env`` can also feed Compose (ports, Postgres
    credentials, provider keys). Provider keys are ``SecretStr`` so they never
    appear in reprs or validation errors.
    """

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    database_url: str = "postgresql://studyloop:studyloop-dev@127.0.0.1:5433/studyloop"

    # Provider selection: "auto" uses a live OpenAI-compatible endpoint when any
    # provider setting is present, otherwise the keyless deterministic demo
    # provider. "openai" requires a live configuration; "demo" forces demo mode.
    llm_provider: str = "auto"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    embedding_base_url: str | None = None
    embedding_api_key: SecretStr | None = None
    embedding_model: str | None = None
    embedding_dimensions: int | None = Field(default=None, ge=1, le=8192)

    # Retrieval defaults (recorded in retrieval_runs and eval reports).
    vector_k: int = Field(default=10, ge=1, le=50)
    lexical_k: int = Field(default=10, ge=1, le=50)
    evidence_k: int = Field(default=6, ge=1, le=20)
    rrf_k: int = Field(default=60, ge=1, le=1000)


def secret_value(value: SecretStr | None) -> str | None:
    """Return a stripped secret string, or None when unset/empty."""
    if value is None:
        return None
    raw = value.get_secret_value().strip()
    return raw or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
