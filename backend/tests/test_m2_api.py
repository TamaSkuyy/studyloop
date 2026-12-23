"""Offline API contract tests for the M2 study-loop and agent routes.

These tests boot the real FastAPI app with a fake database that fails on
connection, so they exercise route registration, request validation, configured
limits, and the clean ``{"detail": ...}`` error envelope without touching
Postgres or a provider. End-to-end behaviour against the Compose database is
covered by ``test_m2_integration.py``.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.deps import get_app_settings, get_database, get_provider
from app.config import Settings
from app.errors import NotFoundError
from app.main import create_app
from app.providers.demo import DemoProvider

DATABASE_URL = "postgresql://tester:secret-password@127.0.0.1:1/studyloop"

NOTEBOOK_ID = "00000000-0000-0000-0000-000000000001"
QUIZ_ID = "00000000-0000-0000-0000-000000000002"
QUESTION_ID = "00000000-0000-0000-0000-000000000003"
FLASHCARD_ID = "00000000-0000-0000-0000-000000000004"
RUN_ID = "00000000-0000-0000-0000-000000000005"


class _FailingConnection:
    async def __aenter__(self) -> None:
        raise NotFoundError("Notebook not found.")

    async def __aexit__(self, *args: object) -> bool:
        return False


class _FailingDatabase:
    def connection(self) -> _FailingConnection:
        return _FailingConnection()


def _client(**overrides: object) -> TestClient:
    config = Settings(
        database_url=DATABASE_URL,
        llm_provider="demo",
        rate_limit_enabled=False,
        **overrides,
    )
    app = create_app(config)
    app.dependency_overrides[get_app_settings] = lambda: config
    app.dependency_overrides[get_provider] = lambda: DemoProvider()
    app.dependency_overrides[get_database] = lambda: _FailingDatabase()
    return TestClient(app)


def _url(path: str) -> str:
    return f"/api/notebooks/{NOTEBOOK_ID}{path}"


# ---------------------------------------------------------------------------
# Route registration
# ---------------------------------------------------------------------------


def test_m2_routes_and_m1_routes_are_registered() -> None:
    paths = create_app(Settings(database_url=DATABASE_URL)).openapi()["paths"]
    expected = {
        "/api/notebooks/{notebook_id}/quizzes": {"get", "post"},
        "/api/notebooks/{notebook_id}/quizzes/{quiz_id}": {"get"},
        "/api/notebooks/{notebook_id}/quizzes/{quiz_id}/grade": {"post"},
        "/api/notebooks/{notebook_id}/flashcards": {"get", "post"},
        "/api/notebooks/{notebook_id}/flashcards/{flashcard_id}/review": {"post"},
        "/api/notebooks/{notebook_id}/progress": {"get"},
        "/api/notebooks/{notebook_id}/notes": {"get", "post"},
        "/api/notebooks/{notebook_id}/sources": {"get"},
        "/api/notebooks/{notebook_id}/sources/{source_id}": {"get"},
        "/api/notebooks/{notebook_id}/agent/chat": {"post"},
        "/api/notebooks/{notebook_id}/agent/runs": {"get"},
        "/api/notebooks/{notebook_id}/agent/runs/{run_id}": {"get"},
    }
    for path, methods in expected.items():
        assert path in paths, f"missing route {path}"
        assert methods <= set(paths[path]), f"missing method on {path}: {paths[path]}"

    # M1 routes stay present.
    for path in (
        "/api/notebooks",
        "/api/notebooks/{notebook_id}",
        "/api/notebooks/{notebook_id}/chat",
        "/api/notebooks/{notebook_id}/sources",
        "/api/conversations/{conversation_id}",
        "/api/meta",
    ):
        assert path in paths, f"missing M1 route {path}"


# ---------------------------------------------------------------------------
# Validation and configured limits
# ---------------------------------------------------------------------------


def test_invalid_notebook_uuid_is_rejected() -> None:
    client = _client()
    assert client.get("/api/notebooks/not-a-uuid/quizzes").status_code == 422
    assert client.get("/api/notebooks/not-a-uuid/progress").status_code == 422
    assert (
        client.post("/api/notebooks/not-a-uuid/agent/chat", json={"message": "hi"}).status_code
        == 422
    )


def test_quiz_and_flashcard_request_validation() -> None:
    client = _client()

    # Quiz creation shape and coarse bounds.
    for bad in (
        {"question_count": 0},
        {"question_count": 21},
        {"question_count": 1.5},
        {"source_ids": [str(i) for i in range(6)]},
        {"concept_ids": [str(i) for i in range(6)]},
        {"source_ids": ["not-a-uuid"]},
        {"difficulty": "extreme"},
        {"title": "x" * 121},
    ):
        response = client.post(_url("/quizzes"), json=bad)
        assert response.status_code == 422, (bad, response.text)

    # Configured cap is enforced before any database access.
    response = client.post(_url("/quizzes"), json={"question_count": 11})
    assert response.status_code == 422
    assert response.json() == {"detail": "question_count must be between 1 and 10."}
    capped = _client(quiz_max_questions=5, flashcard_max_count=5)
    response = capped.post(_url("/quizzes"), json={"question_count": 6})
    assert response.status_code == 422
    assert response.json() == {"detail": "question_count must be between 1 and 5."}

    # Flashcard creation shape and coarse bounds.
    for bad in (
        {"count": 0},
        {"count": 21},
        {"source_ids": [str(i) for i in range(6)]},
        {"concept_ids": [str(i) for i in range(6)]},
        {"count": "many"},
    ):
        response = client.post(_url("/flashcards"), json=bad)
        assert response.status_code == 422, (bad, response.text)

    response = client.post(_url("/flashcards"), json={"count": 11})
    assert response.status_code == 422
    assert response.json() == {"detail": "count must be between 1 and 10."}
    response = capped.post(_url("/flashcards"), json={"count": 6})
    assert response.status_code == 422
    assert response.json() == {"detail": "count must be between 1 and 5."}

    # Flashcard listing query parameter.
    assert client.get(_url("/flashcards?due=maybe")).status_code == 422
    assert client.get(_url("/flashcards?due=true")).status_code == 404


def test_grading_review_and_note_request_validation() -> None:
    client = _client()
    grade_url = _url(f"/quizzes/{QUIZ_ID}/grade")

    for bad in (
        {},
        {"question_id": QUESTION_ID},
        {"answer": "photosynthesis"},
        {"question_id": "not-a-uuid", "answer": "x"},
        {"question_id": QUESTION_ID, "answer": ""},
        {"question_id": QUESTION_ID, "answer": "   "},
        {"question_id": QUESTION_ID, "answer": "x" * 2001},
    ):
        response = client.post(grade_url, json=bad)
        assert response.status_code == 422, (bad, response.text)

    review_url = _url(f"/flashcards/{FLASHCARD_ID}/review")
    for bad in ({}, {"rating": 0}, {"rating": 5}, {"rating": "good"}, {"rating": None}):
        response = client.post(review_url, json=bad)
        assert response.status_code == 422, (bad, response.text)

    for bad in (
        {},
        {"text": ""},
        {"text": "   "},
        {"text": "x" * 4001},
        {"text": "note", "evidence_chunk_ids": ["not-a-uuid"]},
        {"text": "note", "evidence_chunk_ids": "not-a-list"},
    ):
        response = client.post(_url("/notes"), json=bad)
        assert response.status_code == 422, (bad, response.text)


def test_source_pagination_validation() -> None:
    client = _client()
    for query in ("limit=0", "limit=201", "limit=abc"):
        assert client.get(_url(f"/sources?{query}")).status_code == 422, query
    source_url = _url("/sources/00000000-0000-0000-0000-000000000006")
    for query in ("after_ordinal=-1", "limit=0", "limit=21"):
        assert client.get(f"{source_url}?{query}").status_code == 422, query


def test_agent_chat_validation_and_message_cap() -> None:
    client = _client()
    for bad in (
        {},
        {"message": ""},
        {"message": "   "},
        {"message": "x" * 4001},
        {"message": "hi", "conversation_id": "not-a-uuid"},
    ):
        response = client.post(_url("/agent/chat"), json=bad)
        assert response.status_code == 422, (bad, response.text)

    # Configured cap is enforced by the route before touching the database.
    capped = _client(agent_max_message_chars=10)
    response = capped.post(_url("/agent/chat"), json={"message": "x" * 11})
    assert response.status_code == 422
    assert response.json() == {"detail": "Message exceeds the 10 character limit."}

    for query in ("limit=0", "limit=51", "limit=abc"):
        assert client.get(_url(f"/agent/runs?{query}")).status_code == 422, query


# ---------------------------------------------------------------------------
# Unknown notebook → clean 404 envelope on every M2 route
# ---------------------------------------------------------------------------


def test_unknown_notebook_is_404_on_all_m2_routes() -> None:
    client = _client()
    calls: list[tuple[str, str, dict | None]] = [
        ("GET", _url("/quizzes"), None),
        ("POST", _url("/quizzes"), {}),
        ("GET", _url(f"/quizzes/{QUIZ_ID}"), None),
        ("POST", _url(f"/quizzes/{QUIZ_ID}/grade"), {"question_id": QUESTION_ID, "answer": "x"}),
        ("GET", _url("/flashcards"), None),
        ("GET", _url("/flashcards?due=true"), None),
        ("POST", _url("/flashcards"), {}),
        ("POST", _url(f"/flashcards/{FLASHCARD_ID}/review"), {"rating": 3}),
        ("GET", _url("/progress"), None),
        ("GET", _url("/notes"), None),
        ("POST", _url("/notes"), {"text": "remember this"}),
        ("GET", _url("/sources"), None),
        ("GET", _url("/sources/00000000-0000-0000-0000-000000000006"), None),
        ("POST", _url("/agent/chat"), {"message": "hi"}),
        ("GET", _url("/agent/runs"), None),
        ("GET", _url(f"/agent/runs/{RUN_ID}"), None),
    ]
    for method, url, body in calls:
        response = client.request(method, url, json=body)
        assert response.status_code == 404, (method, url, response.text)
        assert response.json() == {"detail": "Notebook not found."}, (method, url)
        # The configured database URL (and its password) never leaks.
        assert "secret-password" not in response.text
        assert "postgresql://" not in response.text
