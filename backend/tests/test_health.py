from fastapi.testclient import TestClient

from app.api.deps import get_database
from app.config import Settings
from app.main import create_app

TEST_DATABASE_URL = "postgresql://tester:secret-password@127.0.0.1:1/studyloop"


class FakeDatabase:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    async def ping(self) -> bool:
        return self.ok


def make_client(db_ok: bool) -> TestClient:
    app = create_app(Settings(database_url=TEST_DATABASE_URL))
    app.dependency_overrides[get_database] = lambda: FakeDatabase(db_ok)
    return TestClient(app)


def test_live_is_ok_without_database() -> None:
    response = make_client(db_ok=False).get("/api/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_ok_when_database_answers() -> None:
    response = make_client(db_ok=True).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "version": "0.1.0",
        "checks": {"database": "ok"},
    }


def test_health_degraded_with_503_when_database_fails() -> None:
    response = make_client(db_ok=False).get("/api/health")
    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "version": "0.1.0",
        "checks": {"database": "error"},
    }


def test_health_never_leaks_credentials() -> None:
    response = make_client(db_ok=False).get("/api/health")
    body = response.text
    assert "secret-password" not in body
    assert "postgresql://" not in body
    assert "tester" not in body
