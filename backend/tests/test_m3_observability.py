"""Offline tests for M3 observability: summary, logs, errors, metering.

Everything runs against a fake database and fake/stub providers; no network,
no Postgres, no real provider calls. The integration test for the real ledger
lives in ``test_m3_observability_integration.py``.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_app_settings, get_database, get_provider
from app.config import Settings
from app.errors import NotFoundError, ProviderFailure
from app.main import create_app
from app.observability.context import endpoint_var, notebook_id_var, request_id_var
from app.observability.logging import log_event, log_fields
from app.observability.metering import MeteredProvider
from app.observability.redaction import REDACTED, sanitize_exception, sanitize_text
from app.observability.summary import build_summary
from app.providers.base import (
    ChatMessage,
    ChatResult,
    EmbeddingResult,
    ModelTurn,
    ProviderError,
)
from app.providers.demo import DemoProvider
from app.security.tokens import issue_token
from app.services.study import estimate_cost_usd

DATABASE_URL = "postgresql://tester:secret-password@127.0.0.1:1/studyloop"
ACCESS_CODE = "studyloop-demo"
NOTEBOOK_ID = "00000000-0000-0000-0000-0000000000a1"
RUN_ID = "00000000-0000-0000-0000-0000000000c3"
CONVERSATION_ID = "00000000-0000-0000-0000-0000000000d4"
NOW = datetime(2026, 1, 2, 12, 0, 0, tzinfo=UTC)


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url": DATABASE_URL,
        "llm_provider": "demo",
        "rate_limit_enabled": False,
        "auth_enabled": False,
        "observability_enabled": True,
    }
    base.update(overrides)
    return Settings(**base)


class _Cursor:
    def __init__(self, row: Any = None, rows: list[Any] | None = None) -> None:
        self._row = row
        self._rows = rows

    async def fetchone(self) -> Any:
        return self._row

    async def fetchall(self) -> list[Any]:
        return list(self._rows or [])


class _Connection:
    def __init__(self, db: _LogDB) -> None:
        self.db = db

    async def __aenter__(self) -> _Connection:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def execute(self, sql: str, params: Any = None) -> _Cursor:
        if "INSERT INTO request_events" in sql:
            if self.db.insert_error is not None:
                raise self.db.insert_error
            self.db.events.append(params)
            return _Cursor()
        if self.db.select_error is not None:
            raise self.db.select_error
        self.db.selects.append((sql, params))
        return _Cursor(row=self.db.rows.get("row"))

    async def commit(self) -> None:
        self.db.commits += 1


class _LogDB:
    """Fake database that records ``request_events`` inserts and can fail reads."""

    def __init__(
        self,
        *,
        select_error: Exception | None = None,
        insert_error: Exception | None = None,
        ping_ok: bool = True,
        rows: dict[str, Any] | None = None,
    ) -> None:
        self.select_error = select_error
        self.insert_error = insert_error
        self.ping_ok = ping_ok
        self.rows = rows or {}
        self.events: list[tuple[Any, ...]] = []
        self.selects: list[tuple[str, Any]] = []
        self.commits = 0

    def connection(self) -> _Connection:
        return _Connection(self)

    async def ping(self) -> bool:
        return self.ping_ok

    def event_dicts(self) -> list[dict[str, Any]]:
        keys = (
            "request_id",
            "method",
            "path",
            "route",
            "status",
            "latency_ms",
            "error_code",
            "error_message",
            "client_ip",
        )
        return [dict(zip(keys, params, strict=True)) for params in self.events]


class _SummaryDB:
    """Fake database returning canned rows for the eight summary queries."""

    def __init__(
        self,
        *,
        requests: dict[str, Any] | None = None,
        usage: dict[str, Any] | None = None,
        agent: dict[str, Any] | None = None,
        retrieval: dict[str, Any] | None = None,
        today: dict[str, Any] | None = None,
        errors: list[dict[str, Any]] | None = None,
        runs: list[dict[str, Any]] | None = None,
        retrievals: list[dict[str, Any]] | None = None,
    ) -> None:
        self.rows = {
            "requests": requests or {"total": 0, "errors": 0, "avg_latency_ms": None},
            "usage": usage
            or {
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "cost_sum": 0,
            },
            "agent": agent
            or {
                "runs": 0,
                "completed": 0,
                "refused": 0,
                "budget_exceeded": 0,
                "invalid_output": 0,
                "error": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "avg_latency_ms": None,
            },
            "retrieval": retrieval or {"runs": 0, "avg_latency_ms": None},
            "today": today or {"calls": 0, "total_tokens": 0, "cost_usd": 0},
            "errors": errors or [],
            "runs": runs or [],
            "retrievals": retrievals or [],
        }
        self.queries: list[tuple[str, Any]] = []
        self.inserts: list[tuple[Any, ...]] = []

    def connection(self) -> _SummaryConnection:
        return _SummaryConnection(self)


class _SummaryConnection:
    def __init__(self, db: _SummaryDB) -> None:
        self.db = db

    async def __aenter__(self) -> _SummaryConnection:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def execute(self, sql: str, params: Any = None) -> _Cursor:
        if "INSERT INTO request_events" in sql:
            self.db.inserts.append(params)
            return _Cursor()
        self.db.queries.append((sql, params))
        if "FROM request_events" in sql:
            if "ORDER BY" in sql:
                return _Cursor(rows=self.db.rows["errors"])
            return _Cursor(row=self.db.rows["requests"])
        if "FROM provider_calls" in sql:
            if "input_tokens" in sql:
                return _Cursor(row=self.db.rows["usage"])
            return _Cursor(row=self.db.rows["today"])
        if "FROM agent_runs" in sql:
            if "JOIN notebooks" in sql:
                return _Cursor(rows=self.db.rows["runs"])
            return _Cursor(row=self.db.rows["agent"])
        if "FROM retrieval_runs" in sql:
            if "JOIN notebooks" in sql:
                return _Cursor(rows=self.db.rows["retrievals"])
            return _Cursor(row=self.db.rows["retrieval"])
        raise AssertionError(f"unexpected summary SQL: {sql}")

    async def commit(self) -> None:
        return None


def _client(
    settings: Settings,
    db: Any = None,
    *,
    token: str | None = None,
    with_database: bool = True,
) -> TestClient:
    app = create_app(settings)
    if with_database:
        app.state.db = db
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_provider] = lambda: DemoProvider()
    if with_database:
        app.dependency_overrides[get_database] = lambda: db
    client = TestClient(app)
    if token is not None:
        client.headers["Authorization"] = f"Bearer {token}"
    return client


def _json_lines(output: str) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and "event" in parsed:
            lines.append(parsed)
    return lines


def _events(output: str, name: str) -> list[dict[str, Any]]:
    return [entry for entry in _json_lines(output) if entry.get("event") == name]


# ---------------------------------------------------------------------------
# build_summary unit tests
# ---------------------------------------------------------------------------


def _rich_summary_db() -> _SummaryDB:
    created = datetime(2026, 1, 2, 11, 30, tzinfo=UTC)
    return _SummaryDB(
        requests={"total": 12, "errors": 1, "avg_latency_ms": 12.6},
        usage={
            "calls": 4,
            "input_tokens": 1000,
            "output_tokens": 500,
            "total_tokens": 1500,
            "cost_sum": 0.002,
        },
        agent={
            "runs": 3,
            "completed": 1,
            "refused": 1,
            "budget_exceeded": 0,
            "invalid_output": 0,
            "error": 1,
            "input_tokens": 1200,
            "output_tokens": 300,
            "avg_latency_ms": 45.4,
        },
        retrieval={"runs": 7, "avg_latency_ms": 20.4},
        today={"calls": 2, "total_tokens": 800, "cost_usd": 0.001},
        errors=[
            {
                "created_at": created,
                "route": "/api/notebooks/{notebook_id}/chat",
                "path": f"/api/notebooks/{NOTEBOOK_ID}/chat",
                "status": 502,
                "error_code": "ProviderFailure",
                "error_message": "The provider is unavailable.",
            }
        ],
        runs=[
            {
                "id": RUN_ID,
                "notebook_id": NOTEBOOK_ID,
                "notebook_title": "Biology",
                "status": "completed",
                "result_kind": "answer",
                "model": "demo-chat",
                "latency_ms": 321,
                "input_tokens": 1200,
                "output_tokens": 300,
                "created_at": created,
            }
        ],
        retrievals=[
            {
                "id": RUN_ID,
                "notebook_id": NOTEBOOK_ID,
                "notebook_title": "Biology",
                "conversation_id": CONVERSATION_ID,
                "query": "q" * 200,
                "latency_ms": 42,
                "created_at": created,
            }
        ],
    )


def _priced_settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "price_input_usd_per_1m": 1.0,
        "price_output_usd_per_1m": 2.0,
        "spend_cap_usd": 5.0,
        "daily_request_limit": 123,
        "daily_token_limit": 456_000,
        "rate_limit_requests_per_minute": 77,
        "rate_limit_heavy_per_minute": 11,
    }
    base.update(overrides)
    return _settings(**base)


def test_summary_exact_shape_and_values() -> None:
    settings = _priced_settings()
    db = _rich_summary_db()
    summary = asyncio.run(build_summary(db, settings, 24, provider=DemoProvider(), now=NOW))

    assert set(summary) == {
        "window_hours",
        "generated_at",
        "auth",
        "provider",
        "requests",
        "provider_usage",
        "agent",
        "retrieval",
        "today",
        "recent_errors",
        "recent_runs",
        "recent_retrievals",
    }
    assert summary["window_hours"] == 24
    assert summary["generated_at"] == NOW.isoformat()
    assert summary["auth"] == {"enabled": False}
    provider = DemoProvider()
    assert summary["provider"] == {
        "name": provider.name,
        "chat_model": provider.chat_model,
        "embedding_model": provider.embedding_model,
    }

    assert summary["requests"] == {
        "total": 12,
        "errors": 1,
        "error_rate": round(1 / 12, 4),
        "avg_latency_ms": 13,
    }
    assert summary["provider_usage"] == {
        "calls": 4,
        "input_tokens": 1000,
        "output_tokens": 500,
        "total_tokens": 1500,
        "estimated_cost_usd": 0.002,
        "cost_available": True,
    }
    assert summary["agent"] == {
        "runs": 3,
        "completed": 1,
        "refused": 1,
        "budget_exceeded": 0,
        "invalid_output": 0,
        "error": 1,
        "input_tokens": 1200,
        "output_tokens": 300,
        "estimated_cost_usd": 0.0018,
        "avg_latency_ms": 45,
    }
    assert summary["retrieval"] == {"runs": 7, "avg_latency_ms": 20}
    assert summary["today"] == {
        "provider_calls": 2,
        "total_tokens": 800,
        "estimated_cost_usd": 0.001,
        "cost_available": True,
        "limits": {
            "daily_request_limit": 123,
            "daily_token_limit": 456_000,
            "spend_cap_usd": 5.0,
            "rate_limit_requests_per_minute": 77,
            "rate_limit_heavy_per_minute": 11,
        },
    }
    assert summary["recent_errors"] == [
        {
            "created_at": datetime(2026, 1, 2, 11, 30, tzinfo=UTC).isoformat(),
            "route": "/api/notebooks/{notebook_id}/chat",
            "status": 502,
            "error_code": "ProviderFailure",
            "message": "The provider is unavailable.",
        }
    ]
    assert summary["recent_runs"] == [
        {
            "id": RUN_ID,
            "notebook_id": NOTEBOOK_ID,
            "notebook_title": "Biology",
            "status": "completed",
            "result_kind": "answer",
            "model": "demo-chat",
            "latency_ms": 321,
            "input_tokens": 1200,
            "output_tokens": 300,
            "cost_usd": 0.0018,
            "created_at": datetime(2026, 1, 2, 11, 30, tzinfo=UTC).isoformat(),
        }
    ]
    assert summary["recent_retrievals"] == [
        {
            "id": RUN_ID,
            "notebook_id": NOTEBOOK_ID,
            "notebook_title": "Biology",
            "conversation_id": CONVERSATION_ID,
            "query_preview": "q" * 120,
            "latency_ms": 42,
            "created_at": datetime(2026, 1, 2, 11, 30, tzinfo=UTC).isoformat(),
        }
    ]

    # Window filters and today's UTC day boundary are passed to Postgres.
    since_params = [params for sql, params in db.queries if "WHERE created_at >= %s" in sql]
    assert (
        since_params.count((NOW - timedelta(hours=24),)) == 4
    )  # requests, usage, agent, retrieval
    assert (datetime(2026, 1, 2, 0, 0, tzinfo=UTC),) in since_params
    assert (NOW - timedelta(hours=24), 10) in since_params


def test_summary_without_prices_reports_unavailable_cost_and_still_reports_limits() -> None:
    settings = _settings(daily_request_limit=300, daily_token_limit=250_000, spend_cap_usd=1.0)
    summary = asyncio.run(
        build_summary(_rich_summary_db(), settings, 24, provider=DemoProvider(), now=NOW)
    )
    assert summary["provider_usage"]["estimated_cost_usd"] is None
    assert summary["provider_usage"]["cost_available"] is False
    assert summary["provider_usage"]["calls"] == 4
    assert summary["agent"]["estimated_cost_usd"] is None
    assert summary["today"]["estimated_cost_usd"] is None
    assert summary["today"]["cost_available"] is False
    assert summary["recent_runs"][0]["cost_usd"] is None
    # Limits are reported honestly regardless of pricing.
    assert summary["today"]["limits"] == {
        "daily_request_limit": 300,
        "daily_token_limit": 250_000,
        "spend_cap_usd": 1.0,
        "rate_limit_requests_per_minute": 180,
        "rate_limit_heavy_per_minute": 30,
    }


def test_summary_empty_window_and_zero_priced_costs() -> None:
    priced = _priced_settings()
    empty = asyncio.run(build_summary(_SummaryDB(), priced, 24, provider=DemoProvider(), now=NOW))
    assert empty["requests"] == {
        "total": 0,
        "errors": 0,
        "error_rate": 0.0,
        "avg_latency_ms": None,
    }
    assert empty["provider_usage"]["estimated_cost_usd"] == 0.0
    assert empty["provider_usage"]["cost_available"] is True
    assert empty["agent"]["estimated_cost_usd"] == 0.0
    assert empty["today"]["estimated_cost_usd"] == 0.0
    assert empty["recent_errors"] == []
    assert empty["recent_runs"] == []
    assert empty["recent_retrievals"] == []
    assert empty["auth"] == {"enabled": False}


def test_summary_error_rate_rounding_and_auth_flag() -> None:
    db = _SummaryDB(requests={"total": 3, "errors": 1, "avg_latency_ms": None})
    settings = _settings(auth_enabled=True, demo_access_code=ACCESS_CODE)
    summary = asyncio.run(build_summary(db, settings, 24, provider=DemoProvider(), now=NOW))
    assert summary["requests"]["error_rate"] == 0.3333
    assert summary["requests"]["avg_latency_ms"] is None
    assert summary["auth"] == {"enabled": True}


@pytest.mark.parametrize(
    ("hours", "expected"),
    [(24, 24), (1, 1), (168, 168), (0, 1), (-5, 1), (999, 168)],
)
def test_summary_clamps_hours_to_one_through_168(hours: int, expected: int) -> None:
    summary = asyncio.run(
        build_summary(_SummaryDB(), _settings(), hours, provider=DemoProvider(), now=NOW)
    )
    assert summary["window_hours"] == expected


def test_summary_recent_errors_fall_back_to_path_and_bound_query_preview() -> None:
    created = datetime(2026, 1, 2, 11, 0, tzinfo=UTC)
    db = _SummaryDB(
        errors=[
            {
                "created_at": created,
                "route": None,
                "path": "/api/raw/path",
                "status": 500,
                "error_code": "InternalServerError",
                "error_message": "boom",
            }
        ],
        retrievals=[
            {
                "id": RUN_ID,
                "notebook_id": NOTEBOOK_ID,
                "notebook_title": None,
                "conversation_id": CONVERSATION_ID,
                "query": "short query",
                "latency_ms": 0,
                "created_at": created,
            }
        ],
    )
    summary = asyncio.run(build_summary(db, _settings(), 24, provider=DemoProvider(), now=NOW))
    assert summary["recent_errors"][0]["route"] == "/api/raw/path"
    assert summary["recent_retrievals"][0]["query_preview"] == "short query"
    assert summary["recent_retrievals"][0]["notebook_title"] is None


# ---------------------------------------------------------------------------
# /api/observability/summary + /api/meta HTTP
# ---------------------------------------------------------------------------


def test_summary_endpoint_requires_auth_and_reports_shape() -> None:
    settings = _settings(auth_enabled=True, demo_access_code=ACCESS_CODE)
    db = _rich_summary_db()
    token = issue_token(settings).token

    anonymous = _client(settings, db)
    blocked = anonymous.get("/api/observability/summary")
    assert blocked.status_code == 401
    assert blocked.json() == {"detail": "Authentication required."}

    client = _client(settings, db, token=token)
    response = client.get("/api/observability/summary")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert set(payload) == {
        "window_hours",
        "generated_at",
        "auth",
        "provider",
        "requests",
        "provider_usage",
        "agent",
        "retrieval",
        "today",
        "recent_errors",
        "recent_runs",
        "recent_retrievals",
    }
    assert payload["window_hours"] == 24
    assert payload["auth"] == {"enabled": True}
    assert payload["requests"]["total"] == 12
    assert payload["recent_errors"][0]["error_code"] == "ProviderFailure"
    assert payload["today"]["limits"]["daily_request_limit"] == 300

    assert client.get("/api/observability/summary?hours=6").json()["window_hours"] == 6
    assert client.get("/api/observability/summary?hours=0").json()["window_hours"] == 1
    assert client.get("/api/observability/summary?hours=999").json()["window_hours"] == 168
    assert client.get("/api/observability/summary?hours=abc").status_code == 422
    assert client.get("/api/observability/summary?hours=1.5").status_code == 422

    meta = client.get("/api/meta")
    assert meta.status_code == 200
    assert meta.json()["auth"] == {"enabled": True}


def test_summary_endpoint_returns_404_when_observability_disabled() -> None:
    settings = _settings(observability_enabled=False)
    client = _client(settings, _SummaryDB())
    response = client.get("/api/observability/summary")
    assert response.status_code == 404
    assert response.json() == {"detail": "Observability is not enabled."}

    # With auth enabled the bearer gate wins over the 404.
    auth_settings = _settings(
        observability_enabled=False, auth_enabled=True, demo_access_code=ACCESS_CODE
    )
    anonymous = _client(auth_settings, _SummaryDB())
    assert anonymous.get("/api/observability/summary").status_code == 401
    token = issue_token(auth_settings).token
    authed = _client(auth_settings, _SummaryDB(), token=token)
    assert authed.get("/api/observability/summary").status_code == 404


# ---------------------------------------------------------------------------
# Structured logs
# ---------------------------------------------------------------------------


def test_http_request_log_is_one_structured_json_line(capsys: pytest.CaptureFixture[str]) -> None:
    client = _client(_settings(), _LogDB())
    response = client.get("/api/meta")
    assert response.status_code == 200
    output = capsys.readouterr().out
    lines = _events(output, "http_request")
    assert len(lines) == 1
    line = lines[0]
    assert set(line) == {
        "ts",
        "level",
        "event",
        "request_id",
        "method",
        "route",
        "status",
        "latency_ms",
        "client_ip",
    }
    assert line["level"] == "info"
    assert line["method"] == "GET"
    assert line["route"] == "/api/meta"
    assert line["status"] == 200
    assert isinstance(line["latency_ms"], int) and line["latency_ms"] >= 0
    assert line["client_ip"] == "testclient"
    assert line["request_id"] == response.headers["x-request-id"]
    uuid.UUID(line["request_id"])
    datetime.fromisoformat(line["ts"])
    assert _events(output, "app_error") == []


def test_log_json_false_emits_plain_text(capsys: pytest.CaptureFixture[str]) -> None:
    client = _client(_settings(log_json=False), _LogDB())
    assert client.get("/api/meta").status_code == 200
    output = capsys.readouterr().out
    assert output.strip()
    assert not output.lstrip().startswith("{")
    assert " http_request " in output
    assert "route=/api/meta" in output
    assert "status=200" in output


def test_logs_never_include_query_strings_tokens_or_codes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = _settings(auth_enabled=True, demo_access_code=ACCESS_CODE)
    client = _client(settings, _LogDB())
    token = issue_token(settings).token
    secret_query = "super-secret-query-value"
    client.get(
        f"/api/meta?query={secret_query}",
        headers={"Authorization": f"Bearer {token}"},
    )
    client.post("/api/auth/login", json={"access_code": "rejected-code-xyz"})
    output = capsys.readouterr().out
    assert secret_query not in output
    assert "rejected-code-xyz" not in output
    assert ACCESS_CODE not in output
    assert token not in output
    assert "Bearer" not in output
    assert "access_code" not in output
    assert "Authorization" not in output
    lines = _events(output, "http_request")
    assert {line["route"] for line in lines} == {"/api/meta", "/api/auth/login"}
    # Login failures are client errors: warning, no app_error.
    assert _events(output, "app_error") == []


def test_log_event_and_log_fields_helpers() -> None:
    log_event("custom_event", level="warning", request_id="r1", count=2)
    logger = __import__("logging").getLogger("studyloop")
    record = logger.makeRecord(
        "studyloop",
        30,
        __file__,
        1,
        "custom_event",
        (),
        None,
        extra={"_event": "x", "_fields": {"a": 1}},
    )
    assert log_fields(record) == {"a": 1}


def test_health_requests_are_not_logged(capsys: pytest.CaptureFixture[str]) -> None:
    client = _client(_settings(), _LogDB())
    assert client.get("/api/health/live").status_code == 200
    assert client.get("/api/health").status_code == 200
    output = capsys.readouterr().out
    assert _events(output, "http_request") == []
    assert output.strip() == ""


# ---------------------------------------------------------------------------
# Error responses, app_error logs, and request_events rows
# ---------------------------------------------------------------------------


def test_service_error_5xx_returns_json_records_event_and_logs_app_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = _LogDB(select_error=ProviderFailure("The model provider is unavailable."))
    client = _client(_settings(), db)
    response = client.get(f"/api/notebooks/{NOTEBOOK_ID}")
    assert response.status_code == 502
    assert response.json() == {"detail": "The model provider is unavailable."}
    assert response.headers["content-type"].startswith("application/json")
    request_id = response.headers["x-request-id"]

    output = capsys.readouterr().out
    app_errors = _events(output, "app_error")
    assert len(app_errors) == 1
    error = app_errors[0]
    assert error["level"] == "error"
    assert error["request_id"] == request_id
    assert error["route"] == "/api/notebooks/{notebook_id}"
    assert error["status"] == 502
    assert error["code"] == "ProviderFailure"
    assert error["error_type"] == "ProviderFailure"
    assert error["message"] == "The model provider is unavailable."
    assert "Traceback" not in output

    http_lines = _events(output, "http_request")
    assert len(http_lines) == 1
    assert http_lines[0]["status"] == 502
    assert http_lines[0]["level"] == "error"
    assert http_lines[0]["route"] == "/api/notebooks/{notebook_id}"

    events = db.event_dicts()
    assert len(events) == 1
    event = events[0]
    assert event["request_id"] == request_id
    assert event["method"] == "GET"
    assert event["path"] == f"/api/notebooks/{NOTEBOOK_ID}"
    assert event["route"] == "/api/notebooks/{notebook_id}"
    assert event["status"] == 502
    assert event["error_code"] == "ProviderFailure"
    assert event["error_message"] == "The model provider is unavailable."
    assert event["client_ip"] == "testclient"


def test_service_error_4xx_is_recorded_without_error_fields_or_app_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = _LogDB(select_error=NotFoundError("Notebook not found."))
    client = _client(_settings(), db)
    response = client.get(f"/api/notebooks/{NOTEBOOK_ID}")
    assert response.status_code == 404
    assert response.json() == {"detail": "Notebook not found."}

    output = capsys.readouterr().out
    assert _events(output, "app_error") == []
    http_lines = _events(output, "http_request")
    assert len(http_lines) == 1
    assert http_lines[0]["level"] == "warning"
    assert http_lines[0]["status"] == 404

    events = db.event_dicts()
    assert len(events) == 1
    assert events[0]["status"] == 404
    assert events[0]["error_code"] is None
    assert events[0]["error_message"] is None
    assert events[0]["route"] == "/api/notebooks/{notebook_id}"


def test_unhandled_exception_returns_clean_500_logs_sanitized_error_and_records_event(
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret_message = (
        "failed connecting to postgresql://user:secret-password@db:5432/studyloop "
        "with key sk-abcdefgh12345678 and code " + ACCESS_CODE
    )
    db = _LogDB(select_error=RuntimeError(secret_message))
    settings = _settings(auth_enabled=True, demo_access_code=ACCESS_CODE)
    token = issue_token(settings).token
    client = _client(settings, db, token=token)
    response = client.get(f"/api/notebooks/{NOTEBOOK_ID}")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}
    assert "Traceback" not in response.text
    assert "secret" not in response.text.lower()
    request_id = response.headers["x-request-id"]

    output = capsys.readouterr().out
    assert "Traceback" not in output
    assert "secret-password" not in output
    assert "sk-abcdefgh12345678" not in output
    assert ACCESS_CODE not in output

    app_errors = _events(output, "app_error")
    assert len(app_errors) == 1
    error = app_errors[0]
    assert error["request_id"] == request_id
    assert error["route"] == "/api/notebooks/{notebook_id}"
    assert error["status"] == 500
    assert error["code"] == "InternalServerError"
    assert error["error_type"] == "RuntimeError"
    assert "postgresql://[redacted]" in error["message"]
    assert REDACTED in error["message"]
    assert len(error["message"]) <= 500
    assert "\n" not in error["message"]
    http_lines = _events(output, "http_request")
    assert http_lines[0]["status"] == 500
    assert http_lines[0]["level"] == "error"

    events = db.event_dicts()
    assert len(events) == 1
    assert events[0]["status"] == 500
    assert events[0]["error_code"] == "InternalServerError"
    assert events[0]["error_message"] == error["message"]
    assert events[0]["error_message"] is not None
    assert "secret-password" not in events[0]["error_message"]


def test_request_events_cover_api_routes_except_health(capsys: pytest.CaptureFixture[str]) -> None:
    db = _LogDB(select_error=NotFoundError("Notebook not found."))
    client = _client(_settings(), db)

    meta = client.get("/api/meta")
    assert meta.status_code == 200
    assert client.get("/api/health/live").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert client.get("/openapi.json").status_code == 200
    assert client.post("/api/notebooks", json={}).status_code == 422
    notebook = client.get(f"/api/notebooks/{NOTEBOOK_ID}")
    assert notebook.status_code == 404
    unknown = client.get(f"/api/unknown/{NOTEBOOK_ID}")
    assert unknown.status_code == 404

    events = db.event_dicts()
    assert len(events) == 4
    by_path = {(event["method"], event["path"]): event for event in events}

    meta_event = by_path[("GET", "/api/meta")]
    assert meta_event["route"] == "/api/meta"
    assert meta_event["status"] == 200
    assert meta_event["request_id"] == meta.headers["x-request-id"]
    assert meta_event["error_code"] is None
    assert meta_event["error_message"] is None
    assert meta_event["client_ip"] == "testclient"
    assert isinstance(meta_event["latency_ms"], int) and meta_event["latency_ms"] >= 0

    post_event = by_path[("POST", "/api/notebooks")]
    assert post_event["route"] == "/api/notebooks"
    assert post_event["status"] == 422
    assert post_event["error_code"] is None

    notebook_event = by_path[("GET", f"/api/notebooks/{NOTEBOOK_ID}")]
    assert notebook_event["route"] == "/api/notebooks/{notebook_id}"
    assert notebook_event["status"] == 404
    assert notebook_event["request_id"] == notebook.headers["x-request-id"]

    unknown_event = by_path[("GET", f"/api/unknown/{NOTEBOOK_ID}")]
    assert unknown_event["route"] == "/api/unknown/{id}"
    assert unknown_event["status"] == 404
    assert unknown_event["request_id"] == unknown.headers["x-request-id"]

    # Health endpoints produce neither request_events rows nor log lines.
    output = capsys.readouterr().out
    routes = {line["route"] for line in _events(output, "http_request")}
    assert routes == {
        "/api/meta",
        "/api/notebooks",
        "/api/notebooks/{notebook_id}",
        "/api/unknown/{id}",
    }


def test_request_event_insert_failure_is_logged_and_swallowed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = _LogDB(insert_error=RuntimeError("event insert failed"))
    client = _client(_settings(), db)
    assert client.get("/api/meta").status_code == 200
    assert client.get("/api/meta").status_code == 200
    output = capsys.readouterr().out
    errors = _events(output, "request_event_error")
    assert len(errors) == 2
    assert errors[0]["level"] == "error"
    assert errors[0]["error_type"] == "RuntimeError"
    assert "event insert failed" in errors[0]["message"]
    assert len(_events(output, "http_request")) == 2


def test_request_events_are_skipped_without_an_attached_database(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Plain TestClient(app) does not run the lifespan, so app.state.db is unset.
    client = _client(_settings(), with_database=False)
    assert client.get("/api/meta").status_code == 200
    output = capsys.readouterr().out
    assert len(_events(output, "http_request")) == 1
    assert _events(output, "request_event_error") == []


# ---------------------------------------------------------------------------
# Redaction helpers
# ---------------------------------------------------------------------------


def test_sanitize_text_redacts_secrets_keys_and_dsns() -> None:
    settings = _settings(
        demo_access_code=ACCESS_CODE,
        llm_api_key="provider-key-value",
        session_secret="signing-secret-value",
    )
    raw = (
        "provider-key-value failed for studyloop-demo with signing-secret-value "
        "using sk-abcdefgh12345678 at postgresql://u:secret-password@db:5432/studyloop"
    )
    cleaned = sanitize_text(raw, settings)
    assert "provider-key-value" not in cleaned
    assert ACCESS_CODE not in cleaned
    assert "signing-secret-value" not in cleaned
    assert "sk-abcdefgh12345678" not in cleaned
    assert "postgresql://[redacted]" in cleaned
    assert cleaned.count(REDACTED) >= 4


def test_sanitize_text_collapses_whitespace_and_bounds_length() -> None:
    settings = _settings()
    collapsed = sanitize_text("line one\n\tline two   line three", settings)
    assert collapsed == "line one line two line three"
    long_text = "x" * 900
    cleaned = sanitize_text(long_text, settings)
    assert len(cleaned) == 500
    assert cleaned.endswith("…")
    assert sanitize_text("short", settings, limit=3) == "sh…"
    assert sanitize_text("   ", settings) == ""


def test_sanitize_exception_falls_back_to_type_name() -> None:
    settings = _settings()
    assert sanitize_exception(RuntimeError(""), settings) == "RuntimeError"
    assert sanitize_exception(RuntimeError("  \n "), settings) == "RuntimeError"
    assert sanitize_exception(ProviderError("boom"), settings) == "boom"


# ---------------------------------------------------------------------------
# estimate_cost_usd
# ---------------------------------------------------------------------------


def test_estimate_cost_usd() -> None:
    unpriced = _settings()
    assert estimate_cost_usd({"input_tokens": 1000, "output_tokens": 1000}, unpriced) is None
    assert estimate_cost_usd({}, unpriced) is None

    priced = _settings(price_input_usd_per_1m=3.0, price_output_usd_per_1m=15.0)
    assert estimate_cost_usd({"input_tokens": 1000, "output_tokens": 1000}, priced) == 0.018
    assert estimate_cost_usd({"input_tokens": 0, "output_tokens": 0}, priced) == 0.0
    # Rounded to six decimal places.
    tiny = _settings(price_input_usd_per_1m=0.1, price_output_usd_per_1m=0.0)
    assert estimate_cost_usd({"input_tokens": 1, "output_tokens": 0}, tiny) == 0.0
    assert estimate_cost_usd({"input_tokens": 10, "output_tokens": 0}, tiny) == 0.000001
    # Either side priced is enough to enable cost reporting.
    half = _settings(price_input_usd_per_1m=0.0, price_output_usd_per_1m=2.0)
    assert estimate_cost_usd({"input_tokens": 1000, "output_tokens": 500}, half) == 0.001


# ---------------------------------------------------------------------------
# MeteredProvider (offline: insert_provider_call is monkeypatched)
# ---------------------------------------------------------------------------


class _StubProvider:
    name = "stub"
    chat_model = "stub-chat"
    embedding_model = "stub-embed"
    embedding_dimensions = 3

    def __init__(self) -> None:
        self.closed = False
        self.chat_calls = 0
        self.embed_calls = 0
        self.complete_calls = 0
        self.error: BaseException | None = None

    def _maybe_raise(self) -> None:
        if self.error is not None:
            raise self.error

    async def chat(self, messages: Any) -> ChatResult:
        self.chat_calls += 1
        self._maybe_raise()
        return ChatResult(
            content="answer",
            model="stub-chat-v1",
            usage={"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
        )

    async def embed(self, texts: Any) -> EmbeddingResult:
        self.embed_calls += 1
        self._maybe_raise()
        return EmbeddingResult(
            vectors=[[0.0, 0.0, 0.0] for _ in texts],
            model="stub-embed-v2",
            dimensions=3,
            usage={"prompt_tokens": 12, "total_tokens": 12},
        )

    async def complete(
        self, messages: Any, tools: Any, *, max_output_tokens: int | None = None
    ) -> ModelTurn:
        self.complete_calls += 1
        self._maybe_raise()
        return ModelTurn(
            content="turn",
            model="stub-chat-v1",
            usage={"input_tokens": 7, "output_tokens": 3},
        )

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def recorded_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    async def _fake_insert(settings: Settings, row: dict[str, Any]) -> None:
        rows.append(row)

    monkeypatch.setattr("app.observability.metering.insert_provider_call", _fake_insert)
    return rows


def _in_request_context(request_id: str = "req-1") -> tuple[Any, Any, Any]:
    return (
        request_id_var.set(request_id),
        endpoint_var.set("/api/notebooks/{notebook_id}/chat"),
        notebook_id_var.set(NOTEBOOK_ID),
    )


def _reset_context(tokens: tuple[Any, Any, Any]) -> None:
    request_id_var.reset(tokens[0])
    endpoint_var.reset(tokens[1])
    notebook_id_var.reset(tokens[2])


def test_metered_provider_forwards_attributes_and_close(
    recorded_calls: list[dict[str, Any]],
) -> None:
    stub = _StubProvider()
    metered = MeteredProvider(stub, _settings())
    assert metered.name == "stub"
    assert metered.chat_model == "stub-chat"
    assert metered.embedding_model == "stub-embed"
    assert metered.embedding_dimensions == 3

    async def _run() -> None:
        await metered.aclose()

    asyncio.run(_run())
    assert stub.closed is True


def test_metered_provider_records_chat_embed_complete_with_context_and_cost(
    recorded_calls: list[dict[str, Any]],
) -> None:
    settings = _settings(price_input_usd_per_1m=1.0, price_output_usd_per_1m=2.0)
    metered = MeteredProvider(_StubProvider(), settings)
    tokens = _in_request_context("req-abc")
    try:

        async def _run() -> None:
            chat = await metered.chat([ChatMessage(role="user", content="hi")])
            assert chat.content == "answer"
            embed = await metered.embed(["a", "b"])
            assert len(embed.vectors) == 2
            turn = await metered.complete([], [])
            assert turn.content == "turn"

        asyncio.run(_run())
    finally:
        _reset_context(tokens)

    assert [row["method"] for row in recorded_calls] == ["chat", "embed", "complete"]
    chat, embed, complete = recorded_calls

    assert chat == {
        "request_id": "req-abc",
        "endpoint": "/api/notebooks/{notebook_id}/chat",
        "notebook_id": NOTEBOOK_ID,
        "provider": "stub",
        "method": "chat",
        "model": "stub-chat-v1",
        "input_tokens": 1000,
        "output_tokens": 500,
        "total_tokens": 1500,
        "cost_usd": 0.002,
        "latency_ms": chat["latency_ms"],
        "status": "ok",
        "error_code": None,
    }
    assert isinstance(chat["latency_ms"], int) and chat["latency_ms"] >= 0

    assert embed["model"] == "stub-embed-v2"
    assert embed["input_tokens"] == 12
    assert embed["output_tokens"] == 0
    assert embed["total_tokens"] == 12
    assert embed["cost_usd"] == 0.000012
    assert embed["status"] == "ok"
    assert embed["error_code"] is None
    assert embed["request_id"] == "req-abc"
    assert embed["notebook_id"] == NOTEBOOK_ID

    assert complete["model"] == "stub-chat-v1"
    assert complete["input_tokens"] == 7
    assert complete["output_tokens"] == 3
    assert complete["total_tokens"] == 10
    assert complete["cost_usd"] == 0.000013
    assert complete["status"] == "ok"
    assert complete["error_code"] is None
    assert complete["request_id"] == "req-abc"


def test_metered_provider_records_null_cost_when_prices_unset(
    recorded_calls: list[dict[str, Any]],
) -> None:
    settings = _settings()
    metered = MeteredProvider(_StubProvider(), settings)

    async def _run() -> None:
        await metered.chat([ChatMessage(role="user", content="hi")])
        await metered.embed(["a"])
        await metered.complete([], [])

    asyncio.run(_run())
    assert [row["cost_usd"] for row in recorded_calls] == [None, None, None]
    assert [row["total_tokens"] for row in recorded_calls] == [1500, 12, 10]


def test_metered_provider_records_context_outside_a_request(
    recorded_calls: list[dict[str, Any]],
) -> None:
    metered = MeteredProvider(_StubProvider(), _settings())

    async def _run() -> None:
        await metered.chat([ChatMessage(role="user", content="hi")])

    asyncio.run(_run())
    row = recorded_calls[0]
    assert row["request_id"] is None
    assert row["endpoint"] == "unknown"
    assert row["notebook_id"] is None


@pytest.mark.parametrize("method", ["chat", "embed", "complete"])
def test_metered_provider_records_errors_then_reraises(
    method: str, recorded_calls: list[dict[str, Any]]
) -> None:
    settings = _settings()
    stub = _StubProvider()
    stub.error = ProviderError("upstream exploded")
    metered = MeteredProvider(stub, settings)
    tokens = _in_request_context("req-err")
    try:

        async def _run() -> None:
            if method == "chat":
                await metered.chat([ChatMessage(role="user", content="hi")])
            elif method == "embed":
                await metered.embed(["a"])
            else:
                await metered.complete([], [])

        with pytest.raises(ProviderError, match="upstream exploded"):
            asyncio.run(_run())
    finally:
        _reset_context(tokens)

    assert len(recorded_calls) == 1
    row = recorded_calls[0]
    assert row["method"] == method
    assert row["status"] == "error"
    assert row["error_code"] == "ProviderError"
    assert row["input_tokens"] == 0
    assert row["output_tokens"] == 0
    assert row["total_tokens"] == 0
    assert row["cost_usd"] is None
    assert row["request_id"] == "req-err"
    assert row["notebook_id"] == NOTEBOOK_ID
    assert isinstance(row["latency_ms"], int) and row["latency_ms"] >= 0


def test_metered_provider_records_timeout_error_code(
    recorded_calls: list[dict[str, Any]],
) -> None:
    stub = _StubProvider()
    stub.error = TimeoutError("slow")
    metered = MeteredProvider(stub, _settings())

    async def _run() -> None:
        await metered.chat([ChatMessage(role="user", content="hi")])

    with pytest.raises(TimeoutError):
        asyncio.run(_run())
    assert recorded_calls[0]["error_code"] == "TimeoutError"
    assert recorded_calls[0]["status"] == "error"


def test_metered_provider_swallows_recording_failure_and_logs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def _failing_insert(settings: Settings, row: dict[str, Any]) -> None:
        raise RuntimeError("ledger insert failed")

    monkeypatch.setattr("app.observability.metering.insert_provider_call", _failing_insert)
    metered = MeteredProvider(_StubProvider(), _settings())

    async def _run() -> ChatResult:
        return await metered.chat([ChatMessage(role="user", content="hi")])

    result = asyncio.run(_run())
    assert result.content == "answer"
    output = capsys.readouterr().out
    errors = _events(output, "metering_error")
    assert len(errors) == 1
    assert errors[0]["level"] == "error"
    assert errors[0]["provider"] == "stub"
    assert errors[0]["method"] == "chat"
    assert errors[0]["error_type"] == "RuntimeError"
    assert "ledger insert failed" in errors[0]["message"]
