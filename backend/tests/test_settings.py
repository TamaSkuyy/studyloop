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
