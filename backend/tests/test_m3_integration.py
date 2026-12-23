"""DB-backed M3 integration checks against the Compose database.

Run with ``make test-integration`` (or set ``STUDYLOOP_TEST_DATABASE_URL``).
Covers auth over the real app, ``provider_calls`` metering with request
context and configured prices, agent runs and retrieval rows in the summary,
5xx error recording, daily caps reading the real ledger, and the sliding
window. No network or API keys: the deterministic demo provider is used.
Every notebook is prefixed ``itest-m3-`` and created observability rows are
removed at teardown.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.api.deps import get_provider
from app.config import Settings
from app.main import create_app
from app.migrate import migrate
from app.observability.limits import (
    DAILY_REQUEST_LIMIT_MESSAGE,
    DAILY_SPEND_LIMIT_MESSAGE,
    DAILY_TOKEN_LIMIT_MESSAGE,
    RATE_LIMIT_MESSAGE,
)
from app.providers.demo import DemoProvider
from app.security.tokens import issue_token

DATABASE_URL = os.environ.get("STUDYLOOP_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="STUDYLOOP_TEST_DATABASE_URL is not set"),
]

ACCESS_CODE = "itest-m3-access-code"
NOTE = (
    "Plants convert sunlight into chemical energy using chlorophyll in their leaves.\n\n"
    "Chlorophyll absorbs light energy and transfers it to the reaction centers.\n\n"
    "Cells release energy from glucose during cellular respiration.\n\n"
    "Water moves through the xylem and evaporates from the stomata of the leaf.\n"
)
AGENT_QUESTION = "What do plants use to convert sunlight into chemical energy?"

TRACKED_REQUEST_IDS: list[str] = []


class _TrackingClient(TestClient):
    """TestClient that remembers ``X-Request-ID`` for teardown cleanup."""

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        response = super().request(method, url, **kwargs)
        request_id = response.headers.get("x-request-id")
        if request_id:
            TRACKED_REQUEST_IDS.append(request_id)
        return response


class _FailingProvider:
    name = "demo"
    chat_model = "demo-extractive-v1"
    embedding_model = "demo-hash-v1"
    embedding_dimensions = 384

    async def chat(self, messages: Any) -> Any:
        from app.providers.base import ProviderError

        raise ProviderError("Chat provider failed (HTTP 503).")

    async def embed(self, texts: Any) -> Any:
        from app.providers.base import ProviderError

        raise ProviderError("Embedding provider failed (HTTP 503).")

    async def aclose(self) -> None:
        return None


@pytest.fixture(scope="module", autouse=True)
def _migrated() -> None:
    assert DATABASE_URL
    migrate(DATABASE_URL)


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> Iterator[None]:
    yield
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        if TRACKED_REQUEST_IDS:
            conn.execute(
                "DELETE FROM provider_calls WHERE request_id = ANY(%s)",
                (TRACKED_REQUEST_IDS,),
            )
            conn.execute(
                "DELETE FROM request_events WHERE request_id = ANY(%s)",
                (TRACKED_REQUEST_IDS,),
            )
        conn.execute(
            "DELETE FROM provider_calls WHERE notebook_id IN "
            "(SELECT id FROM notebooks WHERE title LIKE 'itest-m3-%')"
        )
        conn.execute("DELETE FROM notebooks WHERE title LIKE 'itest-m3-%'")
        conn.commit()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url": DATABASE_URL,
        "llm_provider": "demo",
        "auth_enabled": False,
        "rate_limit_enabled": False,
        "observability_enabled": True,
    }
    base.update(overrides)
    return Settings(**base)


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _row(sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    rows = _rows(sql, params)
    return rows[0] if rows else None


def _new_notebook(client: TestClient, suffix: str) -> tuple[str, str]:
    title = f"itest-m3-{suffix}-{uuid4().hex[:8]}"
    response = client.post("/api/notebooks", json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()["id"], title


def _add_source(
    client: TestClient,
    notebook_id: str,
    *,
    content: str = NOTE,
    title: str = "M3 notes",
) -> Any:
    return client.post(
        f"/api/notebooks/{notebook_id}/sources",
        json={"kind": "markdown", "title": title, "content": content},
    )


def _utc_today_start() -> datetime:
    now = datetime.now(UTC)
    return datetime(now.year, now.month, now.day, tzinfo=UTC)


def _today_ledger_baseline() -> tuple[int, int, float]:
    row = _row(
        "SELECT COUNT(*) AS calls, COALESCE(SUM(total_tokens), 0) AS total_tokens, "
        "COALESCE(SUM(COALESCE(cost_usd, 0)), 0) AS cost_usd "
        "FROM provider_calls WHERE created_at >= %s",
        (_utc_today_start(),),
    )
    assert row is not None
    return int(row["calls"]), int(row["total_tokens"]), float(row["cost_usd"])


def _expected_cost(input_tokens: int, output_tokens: int, settings: Settings) -> float | None:
    if not settings.prices_configured:
        return None
    cost = (
        input_tokens * settings.price_input_usd_per_1m
        + output_tokens * settings.price_output_usd_per_1m
    ) / 1_000_000
    return round(cost, 6)


def _summary_expectations(
    generated_at: str, exclude_request_id: str | None = None
) -> dict[str, Any]:
    """Re-run the summary's SQL directly to compare against the HTTP payload."""
    assert DATABASE_URL
    generated = datetime.fromisoformat(generated_at)
    since = generated - timedelta(hours=24)
    today_start = datetime(generated.year, generated.month, generated.day, tzinfo=UTC)
    exclude = exclude_request_id or ""
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        requests = conn.execute(
            "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE status >= 500) AS errors, "
            "AVG(latency_ms) AS avg_latency_ms FROM request_events "
            "WHERE created_at >= %s AND request_id <> %s",
            (since, exclude),
        ).fetchone()
        usage = conn.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(input_tokens), 0) AS input_tokens, "
            "COALESCE(SUM(output_tokens), 0) AS output_tokens, "
            "COALESCE(SUM(total_tokens), 0) AS total_tokens, "
            "COALESCE(SUM(COALESCE(cost_usd, 0)), 0) AS cost_sum "
            "FROM provider_calls WHERE created_at >= %s",
            (since,),
        ).fetchone()
        agent = conn.execute(
            "SELECT COUNT(*) AS runs, "
            "COUNT(*) FILTER (WHERE status = 'completed') AS completed, "
            "COUNT(*) FILTER (WHERE status = 'refused') AS refused, "
            "COUNT(*) FILTER (WHERE status = 'budget_exceeded') AS budget_exceeded, "
            "COUNT(*) FILTER (WHERE status = 'invalid_output') AS invalid_output, "
            "COUNT(*) FILTER (WHERE status = 'error') AS error, "
            "COALESCE(SUM(input_tokens), 0) AS input_tokens, "
            "COALESCE(SUM(output_tokens), 0) AS output_tokens, "
            "AVG(latency_ms) AS avg_latency_ms "
            "FROM agent_runs WHERE created_at >= %s",
            (since,),
        ).fetchone()
        retrieval = conn.execute(
            "SELECT COUNT(*) AS runs, AVG(latency_ms) AS avg_latency_ms "
            "FROM retrieval_runs WHERE created_at >= %s",
            (since,),
        ).fetchone()
        today = conn.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(total_tokens), 0) AS total_tokens, "
            "COALESCE(SUM(COALESCE(cost_usd, 0)), 0) AS cost_usd "
            "FROM provider_calls WHERE created_at >= %s",
            (today_start,),
        ).fetchone()
        errors = conn.execute(
            "SELECT created_at, route, path, status, error_code, error_message "
            "FROM request_events WHERE created_at >= %s AND status >= 500 "
            "ORDER BY created_at DESC, id DESC LIMIT 10",
            (since,),
        ).fetchall()
        runs = conn.execute(
            "SELECT r.id, r.notebook_id, n.title AS notebook_title, r.status, r.result_kind, "
            "r.model, r.latency_ms, r.input_tokens, r.output_tokens, r.created_at "
            "FROM agent_runs r LEFT JOIN notebooks n ON n.id = r.notebook_id "
            "WHERE r.created_at >= %s ORDER BY r.created_at DESC, r.id DESC LIMIT 10",
            (since,),
        ).fetchall()
        retrievals = conn.execute(
            "SELECT r.id, r.notebook_id, n.title AS notebook_title, r.conversation_id, "
            "r.query, r.latency_ms, r.created_at "
            "FROM retrieval_runs r LEFT JOIN notebooks n ON n.id = r.notebook_id "
            "WHERE r.created_at >= %s ORDER BY r.created_at DESC, r.id DESC LIMIT 10",
            (since,),
        ).fetchall()
    assert requests is not None
    assert usage is not None
    assert agent is not None
    assert retrieval is not None
    assert today is not None
    return {
        "requests": dict(requests),
        "usage": dict(usage),
        "agent": dict(agent),
        "retrieval": dict(retrieval),
        "today": dict(today),
        "errors": [dict(row) for row in errors],
        "runs": [dict(row) for row in runs],
        "retrievals": [dict(row) for row in retrievals],
    }


def _assert_summary_matches_db(
    summary: dict[str, Any],
    settings: Settings,
    *,
    exclude_request_id: str,
) -> dict[str, Any]:
    expected = _summary_expectations(summary["generated_at"], exclude_request_id=exclude_request_id)
    assert summary["window_hours"] == 24
    assert summary["auth"] == {"enabled": bool(settings.auth_enabled)}
    demo = DemoProvider()
    assert summary["provider"] == {
        "name": "demo",
        "chat_model": demo.chat_model,
        "embedding_model": demo.embedding_model,
    }

    assert summary["requests"]["total"] == int(expected["requests"]["total"])
    assert summary["requests"]["errors"] == int(expected["requests"]["errors"])
    total = int(expected["requests"]["total"])
    errors = int(expected["requests"]["errors"])
    assert summary["requests"]["error_rate"] == (round(errors / total, 4) if total else 0.0)
    avg_latency = expected["requests"]["avg_latency_ms"]
    assert summary["requests"]["avg_latency_ms"] == (
        None if avg_latency is None else int(round(float(avg_latency)))
    )

    priced = settings.prices_configured
    assert summary["provider_usage"]["calls"] == int(expected["usage"]["calls"])
    assert summary["provider_usage"]["input_tokens"] == int(expected["usage"]["input_tokens"])
    assert summary["provider_usage"]["output_tokens"] == int(expected["usage"]["output_tokens"])
    assert summary["provider_usage"]["total_tokens"] == int(expected["usage"]["total_tokens"])
    assert summary["provider_usage"]["cost_available"] is priced
    assert summary["provider_usage"]["estimated_cost_usd"] == (
        round(float(expected["usage"]["cost_sum"]), 6) if priced else None
    )

    assert summary["agent"]["runs"] == int(expected["agent"]["runs"])
    assert summary["agent"]["completed"] == int(expected["agent"]["completed"])
    assert summary["agent"]["refused"] == int(expected["agent"]["refused"])
    assert summary["agent"]["budget_exceeded"] == int(expected["agent"]["budget_exceeded"])
    assert summary["agent"]["invalid_output"] == int(expected["agent"]["invalid_output"])
    assert summary["agent"]["error"] == int(expected["agent"]["error"])
    assert summary["agent"]["input_tokens"] == int(expected["agent"]["input_tokens"])
    assert summary["agent"]["output_tokens"] == int(expected["agent"]["output_tokens"])
    agent_latency = expected["agent"]["avg_latency_ms"]
    assert summary["agent"]["avg_latency_ms"] == (
        None if agent_latency is None else int(round(float(agent_latency)))
    )
    assert summary["agent"]["estimated_cost_usd"] == (
        _expected_cost(
            int(expected["agent"]["input_tokens"]),
            int(expected["agent"]["output_tokens"]),
            settings,
        )
        if priced
        else None
    )

    assert summary["retrieval"]["runs"] == int(expected["retrieval"]["runs"])
    retrieval_latency = expected["retrieval"]["avg_latency_ms"]
    assert summary["retrieval"]["avg_latency_ms"] == (
        None if retrieval_latency is None else int(round(float(retrieval_latency)))
    )

    assert summary["today"]["provider_calls"] == int(expected["today"]["calls"])
    assert summary["today"]["total_tokens"] == int(expected["today"]["total_tokens"])
    assert summary["today"]["cost_available"] is priced
    assert summary["today"]["estimated_cost_usd"] == (
        round(float(expected["today"]["cost_usd"]), 6) if priced else None
    )
    assert summary["today"]["limits"] == {
        "daily_request_limit": settings.daily_request_limit,
        "daily_token_limit": settings.daily_token_limit,
        "spend_cap_usd": settings.spend_cap_usd,
        "rate_limit_requests_per_minute": settings.rate_limit_requests_per_minute,
        "rate_limit_heavy_per_minute": settings.rate_limit_heavy_per_minute,
    }

    assert summary["recent_errors"] == [
        {
            "created_at": row["created_at"].isoformat(),
            "route": row["route"] or row["path"] or "",
            "status": int(row["status"]),
            "error_code": row["error_code"],
            "message": row["error_message"],
        }
        for row in expected["errors"]
    ]
    assert summary["recent_runs"] == [
        {
            "id": str(row["id"]),
            "notebook_id": str(row["notebook_id"]),
            "notebook_title": row["notebook_title"],
            "status": row["status"],
            "result_kind": row["result_kind"],
            "model": row["model"] or "",
            "latency_ms": int(row["latency_ms"] or 0),
            "input_tokens": int(row["input_tokens"] or 0),
            "output_tokens": int(row["output_tokens"] or 0),
            "cost_usd": _expected_cost(
                int(row["input_tokens"] or 0), int(row["output_tokens"] or 0), settings
            ),
            "created_at": row["created_at"].isoformat(),
        }
        for row in expected["runs"]
    ]
    assert summary["recent_retrievals"] == [
        {
            "id": str(row["id"]),
            "notebook_id": str(row["notebook_id"]),
            "notebook_title": row["notebook_title"],
            "conversation_id": str(row["conversation_id"]),
            "query_preview": str(row["query"] or "")[:120],
            "latency_ms": int(row["latency_ms"] or 0),
            "created_at": row["created_at"].isoformat(),
        }
        for row in expected["retrievals"]
    ]
    return expected


# ---------------------------------------------------------------------------
# Auth over the real app
# ---------------------------------------------------------------------------


def test_auth_login_session_protected_routes_tamper_and_expiry() -> None:
    settings = _settings(
        auth_enabled=True,
        demo_access_code=ACCESS_CODE,
        session_ttl_seconds=600,
    )
    app = create_app(settings)
    with _TrackingClient(app) as client:
        assert client.get("/api/notebooks").status_code == 401
        assert client.get("/api/auth/session").json() == {
            "auth_enabled": True,
            "authenticated": False,
        }
        assert client.get("/api/meta").json()["auth"] == {"enabled": True}

        wrong = client.post("/api/auth/login", json={"access_code": "wrong"})
        assert wrong.status_code == 401
        assert wrong.json() == {"detail": "Invalid access code."}

        login = client.post("/api/auth/login", json={"access_code": ACCESS_CODE})
        assert login.status_code == 200, login.text
        body = login.json()
        assert set(body) == {"token", "subject", "expires_at", "ttl_seconds"}
        assert body["subject"] == "demo"
        assert body["ttl_seconds"] == 600
        token = body["token"]
        headers = {"Authorization": f"Bearer {token}"}

        session = client.get("/api/auth/session", headers=headers).json()
        assert session["auth_enabled"] is True
        assert session["authenticated"] is True
        assert session["subject"] == "demo"
        assert "expires_at" in session

        listed = client.get("/api/notebooks", headers=headers)
        assert listed.status_code == 200
        created = client.post("/api/notebooks", json={"title": "itest-m3-auth"}, headers=headers)
        assert created.status_code == 201, created.text
        assert client.get("/api/health/live").status_code == 200
        assert client.get("/api/health").status_code == 200

        assert (
            client.get("/api/notebooks", headers={"Authorization": "Bearer bad.token"}).status_code
            == 401
        )
        assert client.get("/api/notebooks").status_code == 401

        expired = issue_token(settings, now=time.time() - 3600).token
        assert (
            client.get("/api/notebooks", headers={"Authorization": f"Bearer {expired}"}).status_code
            == 401
        )

        assert client.post("/api/auth/logout", headers=headers).json() == {"ok": True}
        # Stateless: logout does not revoke the token server-side.
        assert client.get("/api/notebooks", headers=headers).status_code == 200

    # Health endpoints stayed public and were never recorded.
    assert (
        _rows(
            "SELECT id FROM request_events WHERE request_id = ANY(%s) "
            "AND path LIKE '/api/health%%'",
            (TRACKED_REQUEST_IDS,),
        )
        == []
    )
    assert _rows(
        "SELECT id FROM request_events WHERE request_id = ANY(%s) AND route = '/api/auth/login'",
        (TRACKED_REQUEST_IDS,),
    )


# ---------------------------------------------------------------------------
# Metering, summary, agent runs, errors
# ---------------------------------------------------------------------------


def test_metering_priced_provider_calls_and_summary_matches_the_ledger() -> None:
    settings = _settings(
        auth_enabled=True,
        demo_access_code=ACCESS_CODE,
        price_input_usd_per_1m=1.0,
        price_output_usd_per_1m=2.0,
        daily_request_limit=300,
        daily_token_limit=250_000,
        spend_cap_usd=1.5,
    )
    app = create_app(settings)
    with _TrackingClient(app) as client:
        token = client.post("/api/auth/login", json={"access_code": ACCESS_CODE}).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"

        notebook_id, title = _new_notebook(client, "meter")
        source = _add_source(client, notebook_id)
        assert source.status_code == 201, source.text
        source_request_id = source.headers["x-request-id"]

        chat = client.post(
            f"/api/notebooks/{notebook_id}/chat",
            json={"query": "What do plants use to convert sunlight into chemical energy?"},
        )
        assert chat.status_code == 200, chat.text
        chat_request_id = chat.headers["x-request-id"]

        rows = _rows(
            "SELECT * FROM provider_calls WHERE notebook_id = %s ORDER BY created_at, id",
            (notebook_id,),
        )
        assert rows, "provider calls were not metered"
        methods = [row["method"] for row in rows]
        assert "embed" in methods
        assert "chat" in methods
        assert set(methods) <= {"embed", "chat", "complete"}

        for row in rows:
            assert row["provider"] == "demo"
            assert row["status"] == "ok"
            assert row["error_code"] is None
            assert row["request_id"] in TRACKED_REQUEST_IDS
            assert row["model"]
            assert row["latency_ms"] >= 0
            assert str(row["notebook_id"]) == notebook_id
            endpoint = row["endpoint"]
            assert endpoint in {
                "/api/notebooks/{notebook_id}/sources",
                "/api/notebooks/{notebook_id}/chat",
            }
            input_tokens = int(row["input_tokens"])
            output_tokens = int(row["output_tokens"])
            total_tokens = int(row["total_tokens"])
            if row["request_id"] == source_request_id:
                assert row["method"] == "embed"
            elif row["request_id"] == chat_request_id:
                assert row["method"] in {"embed", "chat"}
            else:  # pragma: no cover - assertion message below explains the failure
                pytest.fail(f"provider call has unexpected request_id: {row}")
            if row["method"] == "embed":
                assert output_tokens == 0
                assert total_tokens == input_tokens
            else:
                assert total_tokens == input_tokens + output_tokens
            expected_cost = _expected_cost(input_tokens, output_tokens, settings)
            assert expected_cost is not None
            assert float(row["cost_usd"]) == expected_cost
            assert float(row["cost_usd"]) > 0

        # The chat request performed both an embed (query vector) and a chat call.
        chat_rows = [row for row in rows if row["request_id"] == chat_request_id]
        assert {row["method"] for row in chat_rows} == {"embed", "chat"}

        # request_events carry the route template, status, and no error fields.
        events = _rows(
            "SELECT * FROM request_events WHERE request_id = ANY(%s)",
            ([source_request_id, chat_request_id],),
        )
        assert {event["route"] for event in events} == {
            "/api/notebooks/{notebook_id}/sources",
            "/api/notebooks/{notebook_id}/chat",
        }
        for event in events:
            assert event["status"] in (200, 201)
            assert event["method"] == "POST"
            assert event["error_code"] is None
            assert event["error_message"] is None
            assert event["client_ip"] == "testclient"

        summary_response = client.get("/api/observability/summary")
        assert summary_response.status_code == 200, summary_response.text
        summary = summary_response.json()
        assert summary["generated_at"]
        expected = _assert_summary_matches_db(
            summary, settings, exclude_request_id=summary_response.headers["x-request-id"]
        )
        assert summary["provider_usage"]["calls"] >= len(rows)
        assert summary["provider_usage"]["input_tokens"] >= sum(
            int(row["input_tokens"]) for row in rows
        )
        assert summary["provider_usage"]["estimated_cost_usd"] is not None
        assert summary["provider_usage"]["estimated_cost_usd"] > 0
        # Recent runs/retrievals may contain rows from other tests in this window.
        assert isinstance(summary["recent_runs"], list)
        assert isinstance(summary["recent_retrievals"], list)
        assert len(expected["errors"]) <= 10
        assert summary["today"]["limits"]["spend_cap_usd"] == 1.5

        # A non-integer hours value is rejected; out-of-range values clamp.
        assert client.get("/api/observability/summary?hours=abc").status_code == 422
        clamped = client.get("/api/observability/summary?hours=0")
        assert clamped.status_code == 200
        assert clamped.json()["window_hours"] == 1
        assert title.startswith("itest-m3-meter-")


def test_agent_run_complete_calls_and_summary_runs_retrievals() -> None:
    settings = _settings(
        price_input_usd_per_1m=1.0,
        price_output_usd_per_1m=2.0,
        daily_request_limit=300,
        daily_token_limit=250_000,
        spend_cap_usd=2.0,
    )
    app = create_app(settings)
    with _TrackingClient(app) as client:
        notebook_id, title = _new_notebook(client, "agent")
        assert _add_source(client, notebook_id).status_code == 201

        response = client.post(
            f"/api/notebooks/{notebook_id}/agent/chat",
            json={"message": AGENT_QUESTION},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        run = body["run"]
        run_id = run["id"]
        agent_request_id = response.headers["x-request-id"]
        assert body["status"] == "completed"

        rows = _rows(
            "SELECT * FROM provider_calls WHERE notebook_id = %s ORDER BY created_at, id",
            (notebook_id,),
        )
        agent_rows = [row for row in rows if row["request_id"] == agent_request_id]
        complete_rows = [row for row in rows if row["method"] == "complete"]
        assert complete_rows, "agent complete calls were not metered"
        assert agent_rows
        for row in agent_rows:
            assert row["endpoint"] == "/api/notebooks/{notebook_id}/agent/chat"
            assert row["provider"] == "demo"
            assert row["status"] == "ok"
            assert row["error_code"] is None
            row_cost = _expected_cost(int(row["input_tokens"]), int(row["output_tokens"]), settings)
            assert row_cost is not None
            assert float(row["cost_usd"]) == row_cost
        assert all(row["cost_usd"] is not None for row in complete_rows)
        assert any(row["method"] == "embed" for row in agent_rows)

        agent_row = _row("SELECT * FROM agent_runs WHERE id = %s", (run_id,))
        assert agent_row is not None
        assert str(agent_row["notebook_id"]) == notebook_id
        assert agent_row["status"] == "completed"
        assert int(agent_row["input_tokens"]) == int(run["input_tokens"])
        assert int(agent_row["output_tokens"]) == int(run["output_tokens"])

        # ``retrieval_runs`` are written by the grounded chat flow; the agent
        # loop searches directly without a retrieval_runs row.
        chat = client.post(
            f"/api/notebooks/{notebook_id}/chat",
            json={"query": AGENT_QUESTION},
        )
        assert chat.status_code == 200, chat.text
        chat_body = chat.json()
        retrieval_rows = _rows(
            "SELECT * FROM retrieval_runs WHERE notebook_id = %s", (notebook_id,)
        )
        assert retrieval_rows, "chat retrieval was not recorded"
        assert {str(row["conversation_id"]) for row in retrieval_rows} == {
            chat_body["conversation_id"]
        }

        summary_response = client.get("/api/observability/summary?hours=24")
        assert summary_response.status_code == 200, summary_response.text
        summary = summary_response.json()
        _assert_summary_matches_db(
            summary, settings, exclude_request_id=summary_response.headers["x-request-id"]
        )

        assert summary["agent"]["runs"] >= 1
        assert summary["agent"]["completed"] >= 1
        assert summary["agent"]["input_tokens"] >= int(run["input_tokens"])
        assert summary["agent"]["output_tokens"] >= int(run["output_tokens"])
        expected_agent_cost = _expected_cost(
            int(summary["agent"]["input_tokens"]),
            int(summary["agent"]["output_tokens"]),
            settings,
        )
        assert summary["agent"]["estimated_cost_usd"] == expected_agent_cost

        recent_runs = summary["recent_runs"]
        assert recent_runs and recent_runs[0]["id"] == run_id
        assert recent_runs[0]["notebook_id"] == notebook_id
        assert recent_runs[0]["notebook_title"] == title
        assert recent_runs[0]["status"] == "completed"
        assert recent_runs[0]["cost_usd"] == _expected_cost(
            int(run["input_tokens"]), int(run["output_tokens"]), settings
        )

        recent_retrievals = summary["recent_retrievals"]
        assert any(
            item["conversation_id"] == chat_body["conversation_id"]
            and item["notebook_id"] == notebook_id
            and item["notebook_title"] == title
            and item["query_preview"]
            and len(item["query_preview"]) <= 120
            for item in recent_retrievals
        )

        # The agent request event is recorded with its template.
        event = _row("SELECT * FROM request_events WHERE request_id = %s", (agent_request_id,))
        assert event is not None
        assert event["route"] == "/api/notebooks/{notebook_id}/agent/chat"
        assert event["path"] == f"/api/notebooks/{notebook_id}/agent/chat"
        assert event["method"] == "POST"
        assert event["status"] == 200
        assert event["error_code"] is None


def test_failing_provider_returns_502_and_summary_reports_recent_error() -> None:
    settings = _settings(
        price_input_usd_per_1m=1.0,
        price_output_usd_per_1m=2.0,
        daily_request_limit=300,
        daily_token_limit=250_000,
        spend_cap_usd=2.0,
    )
    app = create_app(settings)
    with _TrackingClient(app) as client:
        notebook_id, _ = _new_notebook(client, "error")
        assert _add_source(client, notebook_id).status_code == 201

        app.dependency_overrides[get_provider] = lambda: _FailingProvider()
        failed = client.post(
            f"/api/notebooks/{notebook_id}/chat",
            json={"query": "What do plants use to convert sunlight into chemical energy?"},
        )
        app.dependency_overrides.pop(get_provider, None)
        assert failed.status_code == 502
        assert failed.json() == {"detail": "Embedding provider failed (HTTP 503)."}
        failed_request_id = failed.headers["x-request-id"]

        event = _row("SELECT * FROM request_events WHERE request_id = %s", (failed_request_id,))
        assert event is not None
        assert event["route"] == "/api/notebooks/{notebook_id}/chat"
        assert event["status"] == 502
        assert event["error_code"] == "ProviderFailure"
        assert event["error_message"] == "Embedding provider failed (HTTP 503)."

        # A 4xx is recorded with null error fields and is not counted as an error.
        missing = client.get(f"/api/notebooks/{uuid4()}")
        assert missing.status_code == 404
        missing_event = _row(
            "SELECT * FROM request_events WHERE request_id = %s",
            (missing.headers["x-request-id"],),
        )
        assert missing_event is not None
        assert missing_event["status"] == 404
        assert missing_event["error_code"] is None
        assert missing_event["error_message"] is None

        summary_response = client.get("/api/observability/summary?hours=24")
        assert summary_response.status_code == 200, summary_response.text
        summary = summary_response.json()
        _assert_summary_matches_db(
            summary, settings, exclude_request_id=summary_response.headers["x-request-id"]
        )
        assert summary["requests"]["errors"] >= 1
        assert summary["requests"]["error_rate"] > 0
        recent_errors = summary["recent_errors"]
        assert recent_errors
        assert any(
            item["route"] == "/api/notebooks/{notebook_id}/chat"
            and item["status"] == 502
            and item["error_code"] == "ProviderFailure"
            and item["message"] == "Embedding provider failed (HTTP 503)."
            for item in recent_errors
        )
        assert all(item["status"] >= 500 for item in recent_errors)


# ---------------------------------------------------------------------------
# Daily caps against the real ledger + sliding window
# ---------------------------------------------------------------------------


def test_daily_request_cap_blocks_heavy_route_using_real_ledger() -> None:
    baseline_calls, _, _ = _today_ledger_baseline()
    settings = _settings(
        rate_limit_enabled=True,
        rate_limit_requests_per_minute=1000,
        rate_limit_heavy_per_minute=1000,
        daily_request_limit=baseline_calls + 2,
        daily_token_limit=1_000_000,
        spend_cap_usd=0.0,
    )
    app = create_app(settings)
    with _TrackingClient(app) as client:
        notebook_id, _ = _new_notebook(client, "reqcap")
        assert _add_source(client, notebook_id).status_code == 201
        assert _add_source(client, notebook_id).status_code == 201
        rows = _rows(
            "SELECT COUNT(*) AS count FROM provider_calls WHERE notebook_id = %s",
            (notebook_id,),
        )
        assert rows[0]["count"] == 2

        blocked = _add_source(client, notebook_id)
        assert blocked.status_code == 429
        assert blocked.json() == {"detail": DAILY_REQUEST_LIMIT_MESSAGE}
        assert 1 <= int(blocked.headers["retry-after"]) <= 86400
        assert (
            _rows(
                "SELECT COUNT(*) AS count FROM provider_calls WHERE notebook_id = %s",
                (notebook_id,),
            )[0]["count"]
            == 2
        )


def test_daily_token_cap_blocks_heavy_route_using_real_ledger() -> None:
    _, baseline_tokens, _ = _today_ledger_baseline()
    settings = _settings(
        rate_limit_enabled=True,
        rate_limit_requests_per_minute=1000,
        rate_limit_heavy_per_minute=1000,
        daily_request_limit=100_000,
        daily_token_limit=baseline_tokens + 1000,
        spend_cap_usd=0.0,
    )
    long_content = " ".join(f"token{i}" for i in range(1500))
    app = create_app(settings)
    with _TrackingClient(app) as client:
        notebook_id, _ = _new_notebook(client, "tokcap")
        created = _add_source(client, notebook_id, content=long_content)
        assert created.status_code == 201, created.text
        tokens_added = _row(
            "SELECT COALESCE(SUM(total_tokens), 0) AS tokens FROM provider_calls "
            "WHERE notebook_id = %s",
            (notebook_id,),
        )
        assert tokens_added is not None
        assert int(tokens_added["tokens"]) >= 1000

        blocked = _add_source(client, notebook_id)
        assert blocked.status_code == 429
        assert blocked.json() == {"detail": DAILY_TOKEN_LIMIT_MESSAGE}
        assert 1 <= int(blocked.headers["retry-after"]) <= 86400


def test_daily_spend_cap_blocks_heavy_route_using_real_ledger() -> None:
    _, _, baseline_spend = _today_ledger_baseline()
    settings = _settings(
        rate_limit_enabled=True,
        rate_limit_requests_per_minute=1000,
        rate_limit_heavy_per_minute=1000,
        daily_request_limit=100_000,
        daily_token_limit=1_000_000,
        spend_cap_usd=baseline_spend + 0.000001,
        price_input_usd_per_1m=1.0,
        price_output_usd_per_1m=0.0,
    )
    app = create_app(settings)
    with _TrackingClient(app) as client:
        notebook_id, _ = _new_notebook(client, "spendcap")
        created = _add_source(client, notebook_id)
        assert created.status_code == 201, created.text
        row = _row(
            "SELECT cost_usd FROM provider_calls WHERE notebook_id = %s",
            (notebook_id,),
        )
        assert row is not None
        assert row["cost_usd"] is not None and float(row["cost_usd"]) > 0.000001

        blocked = _add_source(client, notebook_id)
        assert blocked.status_code == 429
        assert blocked.json() == {"detail": DAILY_SPEND_LIMIT_MESSAGE}
        assert 1 <= int(blocked.headers["retry-after"]) <= 86400


def test_sliding_window_limit_applies_to_real_app_and_is_logged() -> None:
    settings = _settings(
        rate_limit_enabled=True,
        rate_limit_requests_per_minute=2,
        rate_limit_heavy_per_minute=30,
    )
    app = create_app(settings)
    with _TrackingClient(app) as client:
        assert client.get("/api/notebooks").status_code == 200
        assert client.get("/api/notebooks").status_code == 200
        blocked = client.get("/api/notebooks")
        assert blocked.status_code == 429
        assert blocked.json() == {"detail": RATE_LIMIT_MESSAGE}
        assert 1 <= int(blocked.headers["retry-after"]) <= 60
        assert blocked.headers["x-request-id"]
        # Health endpoints stay outside the limiter.
        assert client.get("/api/health/live").status_code == 200
        assert client.get("/api/health").status_code == 200

        row = _row(
            "SELECT status, route, error_code FROM request_events WHERE request_id = %s",
            (blocked.headers["x-request-id"],),
        )
        assert row is not None
        assert row["status"] == 429
        assert row["route"] == "/api/notebooks"
        assert row["error_code"] is None
