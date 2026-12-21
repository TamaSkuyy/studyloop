"""Runtime configuration, read from the environment and the repo-root .env."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application settings.

    Environment variables take precedence over values in ``.env``. Unknown keys
    are ignored so the same ``.env`` can also feed Compose (ports, Postgres
    credentials, future provider keys).
    """

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql://studyloop:studyloop-dev@127.0.0.1:5433/studyloop"


@lru_cache
def get_settings() -> Settings:
    return Settings()
