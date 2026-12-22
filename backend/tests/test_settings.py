from app.config import Settings
from app.providers.factory import build_provider, provider_mode


def test_empty_environment_values_are_ignored(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.setenv("EMBEDDING_DIMENSIONS", "")
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL", "")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "")
    monkeypatch.setenv("EMBEDDING_API_KEY", "")
    monkeypatch.setenv("EMBEDDING_MODEL", "")

    settings = Settings(_env_file=None)

    assert settings.embedding_dimensions is None
    assert settings.llm_base_url is None
    assert provider_mode(settings) == "demo"
    provider = build_provider(settings)
    assert provider.name == "demo"
    assert provider.embedding_dimensions == 384


def test_m2_defaults_and_env_overrides(monkeypatch):
    settings = Settings(_env_file=None)
    assert settings.agent_max_steps == 8
    assert settings.agent_max_tool_calls == 12
    assert settings.agent_max_output_tokens == 1500
    assert settings.agent_token_budget == 60000
    assert settings.agent_timeout_seconds == 90.0
    assert settings.agent_provider_timeout_seconds == 30.0
    assert settings.agent_max_consecutive_tool_errors == 3
    assert settings.agent_max_repairs == 1
    assert settings.agent_history_messages == 12
    assert settings.agent_max_message_chars == 4000
    assert settings.quiz_max_questions == 10
    assert settings.flashcard_max_count == 10
    assert settings.price_input_usd_per_1m == 0.0
    assert settings.price_output_usd_per_1m == 0.0
    assert settings.secret_redaction_terms == ""

    monkeypatch.setenv("AGENT_MAX_STEPS", "6")
    monkeypatch.setenv("AGENT_MAX_TOOL_CALLS", "9")
    monkeypatch.setenv("AGENT_MAX_OUTPUT_TOKENS", "700")
    monkeypatch.setenv("AGENT_TOKEN_BUDGET", "12345")
    monkeypatch.setenv("AGENT_TIMEOUT_SECONDS", "45.5")
    monkeypatch.setenv("AGENT_PROVIDER_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("AGENT_MAX_CONSECUTIVE_TOOL_ERRORS", "2")
    monkeypatch.setenv("AGENT_MAX_REPAIRS", "0")
    monkeypatch.setenv("AGENT_HISTORY_MESSAGES", "4")
    monkeypatch.setenv("AGENT_MAX_MESSAGE_CHARS", "1200")
    monkeypatch.setenv("QUIZ_MAX_QUESTIONS", "7")
    monkeypatch.setenv("FLASHCARD_MAX_COUNT", "6")
    monkeypatch.setenv("PRICE_INPUT_USD_PER_1M", "0.15")
    monkeypatch.setenv("PRICE_OUTPUT_USD_PER_1M", "0.6")
    monkeypatch.setenv("SECRET_REDACTION_TERMS", "canary-term, other-term")

    settings = Settings(_env_file=None)
    assert settings.agent_max_steps == 6
    assert settings.agent_max_tool_calls == 9
    assert settings.agent_max_output_tokens == 700
    assert settings.agent_token_budget == 12345
    assert settings.agent_timeout_seconds == 45.5
    assert settings.agent_provider_timeout_seconds == 12.5
    assert settings.agent_max_consecutive_tool_errors == 2
    assert settings.agent_max_repairs == 0
    assert settings.agent_history_messages == 4
    assert settings.agent_max_message_chars == 1200
    assert settings.quiz_max_questions == 7
    assert settings.flashcard_max_count == 6
    assert settings.price_input_usd_per_1m == 0.15
    assert settings.price_output_usd_per_1m == 0.6
    assert settings.secret_redaction_terms == "canary-term, other-term"


def test_m2_empty_env_values_fall_back_to_defaults(monkeypatch):
    for name in (
        "AGENT_MAX_STEPS",
        "AGENT_TOKEN_BUDGET",
        "QUIZ_MAX_QUESTIONS",
        "FLASHCARD_MAX_COUNT",
        "PRICE_INPUT_USD_PER_1M",
        "PRICE_OUTPUT_USD_PER_1M",
        "SECRET_REDACTION_TERMS",
    ):
        monkeypatch.setenv(name, "")

    settings = Settings(_env_file=None)
    assert settings.agent_max_steps == 8
    assert settings.agent_token_budget == 60000
    assert settings.quiz_max_questions == 10
    assert settings.flashcard_max_count == 10
    assert settings.price_input_usd_per_1m == 0.0
    assert settings.price_output_usd_per_1m == 0.0
    assert settings.secret_redaction_terms == ""


def test_m2_out_of_range_settings_are_rejected(monkeypatch):
    import pytest
    from pydantic import ValidationError

    for name, value in (
        ("AGENT_MAX_STEPS", "0"),
        ("AGENT_MAX_STEPS", "21"),
        ("AGENT_MAX_TOOL_CALLS", "0"),
        ("AGENT_MAX_OUTPUT_TOKENS", "64"),
        ("AGENT_TOKEN_BUDGET", "999"),
        ("AGENT_TIMEOUT_SECONDS", "0"),
        ("AGENT_PROVIDER_TIMEOUT_SECONDS", "-1"),
        ("AGENT_MAX_CONSECUTIVE_TOOL_ERRORS", "0"),
        ("AGENT_MAX_REPAIRS", "4"),
        ("AGENT_HISTORY_MESSAGES", "51"),
        ("AGENT_MAX_MESSAGE_CHARS", "0"),
        ("QUIZ_MAX_QUESTIONS", "0"),
        ("QUIZ_MAX_QUESTIONS", "21"),
        ("FLASHCARD_MAX_COUNT", "0"),
        ("FLASHCARD_MAX_COUNT", "21"),
        ("PRICE_INPUT_USD_PER_1M", "-0.1"),
        ("PRICE_OUTPUT_USD_PER_1M", "-0.1"),
    ):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)
        monkeypatch.delenv(name, raising=False)


def test_secret_value_extracts_or_returns_none():
    from pydantic import SecretStr

    from app.config import secret_value

    assert secret_value(None) is None
    assert secret_value(SecretStr("")) is None
    assert secret_value(SecretStr("   ")) is None
    assert secret_value(SecretStr(" sk-live-123 ")) == "sk-live-123"
