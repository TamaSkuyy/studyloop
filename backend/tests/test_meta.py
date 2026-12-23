from fastapi.testclient import TestClient

from app.api.deps import get_app_settings, get_database, get_provider
from app.config import Settings
from app.errors import NotFoundError
from app.main import create_app
from app.providers.demo import DemoProvider

DATABASE_URL = "postgresql://tester:secret-password@127.0.0.1:1/studyloop"


class _FailingConnection:
    async def __aenter__(self) -> None:
        raise NotFoundError("Notebook not found.")

    async def __aexit__(self, *args: object) -> bool:
        return False


class _NotFoundDatabase:
    def connection(self) -> _FailingConnection:
        return _FailingConnection()


def _client(settings: Settings | None = None) -> TestClient:
    config = settings or Settings(database_url=DATABASE_URL, rate_limit_enabled=False)
    app = create_app(config)
    app.dependency_overrides[get_app_settings] = lambda: config
    app.dependency_overrides[get_provider] = lambda: DemoProvider()
    app.dependency_overrides[get_database] = lambda: _NotFoundDatabase()
    return TestClient(app)


def test_meta_reports_demo_provider_and_retrieval_defaults() -> None:
    settings = Settings(
        database_url=DATABASE_URL,
        vector_k=7,
        lexical_k=8,
        evidence_k=5,
        rate_limit_enabled=False,
    )
    response = _client(settings).get("/api/meta")
    assert response.status_code == 200
    assert response.json() == {
        "version": "0.2.0",
        "provider": {
            "name": "demo",
            "chat_model": "demo-extractive-v1",
            "embedding_model": "demo-hash-v1",
            "embedding_dimensions": 384,
        },
        "retrieval": {
            "mode": "hybrid",
            "vector_k": 7,
            "lexical_k": 8,
            "rrf_k": 60,
            "evidence_k": 5,
        },
        "prompt_version": "m1-grounded-v1",
        "auth": {"enabled": False},
    }


def test_service_errors_return_clean_detail() -> None:
    response = _client().get("/api/notebooks/00000000-0000-0000-0000-000000000001")
    assert response.status_code == 404
    assert response.json() == {"detail": "Notebook not found."}
    assert "secret-password" not in response.text


def test_request_validation_rejects_bad_payloads() -> None:
    client = _client()
    assert client.post("/api/notebooks", json={"title": "   "}).status_code == 422
    assert client.post("/api/notebooks", json={"title": "x" * 201}).status_code == 422
    assert client.post("/api/notebooks", json={}).status_code == 422
    assert client.post("/api/notebooks/not-a-uuid/chat", json={"query": "hi"}).status_code == 422
    notebook_id = "00000000-0000-0000-0000-000000000001"
    assert (
        client.post(f"/api/notebooks/{notebook_id}/chat", json={"query": "  "}).status_code == 422
    )
    assert (
        client.post(f"/api/notebooks/{notebook_id}/chat", json={"query": "x" * 4001}).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/notebooks/{notebook_id}/sources",
            json={"kind": "pdf", "content": "hi"},
        ).status_code
        == 422
    )
