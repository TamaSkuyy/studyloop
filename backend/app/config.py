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

    # M2 study agent budgets and limits (enforced by app.agent.runner).
    agent_max_steps: int = Field(default=8, ge=1, le=20)
    agent_max_tool_calls: int = Field(default=12, ge=1, le=40)
    agent_max_output_tokens: int = Field(default=1500, ge=128, le=8000)
    agent_token_budget: int = Field(default=60000, ge=1000, le=10_000_000)
    agent_timeout_seconds: float = Field(default=90.0, gt=0, le=600)
    agent_provider_timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    agent_max_consecutive_tool_errors: int = Field(default=3, ge=1, le=10)
    agent_max_repairs: int = Field(default=1, ge=0, le=3)
    agent_history_messages: int = Field(default=12, ge=0, le=50)
    agent_max_message_chars: int = Field(default=4000, ge=1, le=100000)

    # M2 study loop limits.
    quiz_max_questions: int = Field(default=10, ge=1, le=20)
    flashcard_max_count: int = Field(default=10, ge=1, le=20)

    # Optional token pricing for cost estimates (USD per 1M tokens). Both zero
    # means cost is unknown, so trace records report ``cost_usd: null``.
    price_input_usd_per_1m: float = Field(default=0.0, ge=0, le=10000)
    price_output_usd_per_1m: float = Field(default=0.0, ge=0, le=10000)

    # Comma-separated extra terms redacted from saved notes and agent output
    # (terms shorter than 4 characters are ignored).
    secret_redaction_terms: str = ""

    # --- M3: single-user demo auth (stateless HMAC bearer token). Disabled by
    # default for direct local development/tests; Compose turns it on with a
    # documented demo access code. ---
    auth_enabled: bool = False
    demo_access_code: SecretStr | None = None
    session_secret: SecretStr | None = None
    session_ttl_seconds: int = Field(default=86400, ge=300, le=2_592_000)
    cookie_secure: bool = False
    trust_proxy_headers: bool = False

    # --- M3: rate limits and spend caps for the demo stack. ---
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = Field(default=180, ge=1, le=100_000)
    rate_limit_heavy_per_minute: int = Field(default=30, ge=1, le=100_000)
    rate_limit_login_per_minute: int = Field(default=8, ge=1, le=1_000)
    daily_request_limit: int = Field(default=300, ge=1, le=1_000_000)
    daily_token_limit: int = Field(default=250_000, ge=1_000, le=1_000_000_000)
    spend_cap_usd: float = Field(default=1.0, ge=0, le=10_000)

    # --- M3: observability and structured logging. ---
    log_json: bool = True
    log_level: str = "INFO"
    observability_enabled: bool = True

    @property
    def prices_configured(self) -> bool:
        """True when at least one token price is configured (USD cap computable)."""
        return self.price_input_usd_per_1m > 0 or self.price_output_usd_per_1m > 0


def secret_value(value: SecretStr | None) -> str | None:
    """Return a stripped secret string, or None when unset/empty."""
    if value is None:
        return None
    raw = value.get_secret_value().strip()
    return raw or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
