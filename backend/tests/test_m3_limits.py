"""Offline tests for M3 rate limits and daily spend caps (spec §4).

The sliding window is exercised through a real ``create_app`` + TestClient
with a fake database; daily caps are exercised both directly against
``check_daily_caps`` and through heavy provider routes. No network, no real
provider, no Postgres.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_app_settings, get_database, get_provider
from app.config import Settings
from app.errors import RateLimitError, UsageLedgerError
from app.main import create_app
from app.observability.limits import (
    DAILY_REQUEST_LIMIT_MESSAGE,
    DAILY_SPEND_LIMIT_MESSAGE,
    DAILY_TOKEN_LIMIT_MESSAGE,
    LEDGER_UNAVAILABLE_MESSAGE,
    LOGIN_RATE_LIMIT_MESSAGE,
    RATE_LIMIT_MESSAGE,
    check_daily_caps,
    seconds_until_utc_midnight,
    utc_today_start,
)
from app.providers.demo import DemoProvider
from app.security.middleware import client_ip_from_scope
from app.security.rate_limit import SlidingWindowLimiter

DATABASE_URL = "postgresql://tester:secret-password@127.0.0.1:1/studyloop"
ACCESS_CODE = "studyloop-demo"
NOTEBOOK_ID = "00000000-0000-0000-0000-0000000000a1"
QUIZ_ID = "00000000-0000-0000-0000-0000000000b2"

HEAVY_PATHS = [
    f"/api/notebooks/{NOTEBOOK_ID}/sources",
    f"/api/notebooks/{NOTEBOOK_ID}/chat",
    f"/api/notebooks/{NOTEBOOK_ID}/quizzes",
    f"/api/notebooks/{NOTEBOOK_ID}/flashcards",
    f"/api/notebooks/{NOTEBOOK_ID}/quizzes/{QUIZ_ID}/grade",
    f"/api/notebooks/{NOTEBOOK_ID}/agent/chat",
]


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url": DATABASE_URL,
        "llm_provider": "demo",
        "rate_limit_enabled": True,
        "auth_enabled": False,
        "observability_enabled": False,
    }
    base.update(overrides)
    return Settings(**base)


class _Cursor:
    def __init__(self, row: Any = None) -> None:
        self._row = row

    async def fetchone(self) -> Any:
        return self._row

    async def fetchall(self) -> list[Any]:
        return [] if self._row is None else [self._row]


class _Connection:
    def __init__(self, db: _FakeDB) -> None:
        self.db = db

    async def __aenter__(self) -> _Connection:
        if self.db.fail:
            raise RuntimeError("ledger is down")
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def execute(self, sql: str, params: Any = None) -> _Cursor:
        self.db.executed.append((sql, params))
        if "FROM provider_calls" in sql:
            return _Cursor(
                {
                    "calls": self.db.calls,
                    "total_tokens": self.db.total_tokens,
                    "cost_usd": self.db.cost_usd,
                }
            )
        return _Cursor(None)

    async def commit(self) -> None:
        self.db.commits += 1


class _FakeDB:
    def __init__(
        self,
        *,
        calls: int = 0,
        total_tokens: int = 0,
        cost_usd: float = 0.0,
        fail: bool = False,
        ping_ok: bool = True,
    ) -> None:
        self.calls = calls
        self.total_tokens = total_tokens
        self.cost_usd = cost_usd
        self.fail = fail
        self.ping_ok = ping_ok
        self.executed: list[tuple[str, Any]] = []
        self.commits = 0

    def connection(self) -> _Connection:
        return _Connection(self)

    async def ping(self) -> bool:
        return self.ping_ok


def _client(settings: Settings, db: _FakeDB) -> TestClient:
    app = create_app(settings)
    app.state.db = db
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_provider] = lambda: DemoProvider()
    app.dependency_overrides[get_database] = lambda: db
    return TestClient(app)


def _retry_after(response: Any) -> int:
    value = response.headers["retry-after"]
    assert value.isdigit()
    return int(value)


# ---------------------------------------------------------------------------
# Sliding-window limiter unit tests
# ---------------------------------------------------------------------------


def test_limiter_allows_up_to_limit_then_rejects_with_retry_after() -> None:
    limiter = SlidingWindowLimiter(window_seconds=60.0)
    assert limiter.check("general", "1.2.3.4", 2, now=100.0) is None
    assert limiter.check("general", "1.2.3.4", 2, now=100.5) is None
    retry_after = limiter.check("general", "1.2.3.4", 2, now=101.0)
    assert retry_after == 59  # earliest hit (100.0) + 60 - 101.0 = 59
    # The rejected request must not consume quota; the window slides open.
    assert limiter.check("general", "1.2.3.4", 2, now=160.0) is None
    # 100.5 is still inside the window at 160.1, so the bucket is full again.
    assert limiter.check("general", "1.2.3.4", 2, now=160.1) == 1
    assert limiter.check("general", "1.2.3.4", 2, now=160.6) is None
    assert limiter.check("general", "1.2.3.4", 2, now=160.7) == 60


def test_limiter_retry_after_is_at_least_one_second() -> None:
    limiter = SlidingWindowLimiter(window_seconds=60.0)
    assert limiter.check("general", "ip", 1, now=100.0) is None
    # 0.1s before the slot frees: ceil(0.1) == 1, never 0.
    assert limiter.check("general", "ip", 1, now=159.9) == 1


def test_limiter_isolates_buckets_and_keys() -> None:
    limiter = SlidingWindowLimiter()
    assert limiter.check("general", "ip-a", 1, now=10.0) is None
    assert limiter.check("heavy", "ip-a", 1, now=10.0) is None
    assert limiter.check("login", "ip-a", 1, now=10.0) is None
    assert limiter.check("general", "ip-b", 1, now=10.0) is None
    assert limiter.check("general", "ip-a", 1, now=11.0) == 59


def test_limiter_reset_clears_state() -> None:
    limiter = SlidingWindowLimiter()
    assert limiter.check("general", "ip", 1, now=1.0) is None
    assert limiter.check("general", "ip", 1, now=2.0) == 59
    limiter.reset()
    assert limiter.check("general", "ip", 1, now=3.0) is None


def test_client_ip_from_scope_honors_proxy_trust() -> None:
    scope = {
        "type": "http",
        "client": ("198.51.100.9", 4444),
        "headers": [
            (b"x-forwarded-for", b"203.0.113.7, 10.0.0.1"),
            (b"x-real-ip", b"203.0.113.99"),
        ],
    }
    assert client_ip_from_scope(scope, trust_proxy_headers=True) == "203.0.113.7"
    assert client_ip_from_scope(scope, trust_proxy_headers=False) == "198.51.100.9"
    assert client_ip_from_scope({"type": "http", "client": None, "headers": []}, False) == "unknown"
    assert (
        client_ip_from_scope(
            {"type": "http", "client": None, "headers": [(b"x-forwarded-for", b"203.0.113.7")]},
            True,
        )
        == "203.0.113.7"
    )
    assert (
        client_ip_from_scope(
            {"type": "http", "client": None, "headers": [(b"x-forwarded-for", b"  , ")]},
            True,
        )
        == "unknown"
    )


# ---------------------------------------------------------------------------
# Daily cap unit tests
# ---------------------------------------------------------------------------


def test_utc_day_helpers() -> None:
    now = datetime(2026, 3, 4, 23, 59, 30, tzinfo=UTC)
    assert utc_today_start(now) == datetime(2026, 3, 4, 0, 0, tzinfo=UTC)
    assert seconds_until_utc_midnight(now) == 30
    assert seconds_until_utc_midnight(datetime(2026, 3, 4, 0, 0, 0, tzinfo=UTC)) == 86400
    # Naive datetimes are treated as UTC; other tz are converted.
    assert utc_today_start(datetime(2026, 3, 4, 10, 0)) == datetime(2026, 3, 4, 0, 0, tzinfo=UTC)
    jakarta = datetime(2026, 3, 5, 2, 0, tzinfo=timezone(timedelta(hours=7)))
    assert utc_today_start(jakarta) == datetime(2026, 3, 4, 0, 0, tzinfo=UTC)


def test_caps_allow_usage_below_limits() -> None:
    settings = _settings(daily_request_limit=5, daily_token_limit=1000, spend_cap_usd=1.0)
    db = _FakeDB(calls=4, total_tokens=999, cost_usd=0.5)
    import asyncio

    asyncio.run(check_daily_caps(db, settings, now=datetime(2026, 1, 1, 12, 0, tzinfo=UTC)))
    sql, params = db.executed[0]
    assert "FROM provider_calls" in sql
    assert params == (datetime(2026, 1, 1, 0, 0, tzinfo=UTC),)


def test_request_cap_is_checked_first_and_is_inclusive() -> None:
    import asyncio

    settings = _settings(daily_request_limit=5, daily_token_limit=1000, spend_cap_usd=1.0)
    db = _FakeDB(calls=5, total_tokens=1000, cost_usd=9.0)
    now = datetime(2026, 1, 1, 23, 59, 30, tzinfo=UTC)
    with pytest.raises(RateLimitError) as excinfo:
        asyncio.run(check_daily_caps(db, settings, now=now))
    exc = excinfo.value
    assert exc.status_code == 429
    assert exc.message == DAILY_REQUEST_LIMIT_MESSAGE
    assert exc.headers == {"Retry-After": "30"}


def test_token_cap_triggers_when_tokens_reach_limit() -> None:
    import asyncio

    settings = _settings(daily_request_limit=5, daily_token_limit=1000, spend_cap_usd=1.0)
    db = _FakeDB(calls=1, total_tokens=1000, cost_usd=9.0)
    now = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
    with pytest.raises(RateLimitError) as excinfo:
        asyncio.run(check_daily_caps(db, settings, now=now))
    assert excinfo.value.message == DAILY_TOKEN_LIMIT_MESSAGE
    assert excinfo.value.headers == {"Retry-After": "86400"}


def test_spend_cap_triggers_only_when_prices_configured_and_cap_positive() -> None:
    import asyncio

    now = datetime(2026, 1, 1, 6, 0, tzinfo=UTC)
    priced = _settings(
        daily_request_limit=5,
        daily_token_limit=1000,
        spend_cap_usd=1.0,
        price_input_usd_per_1m=1.0,
        price_output_usd_per_1m=2.0,
    )
    db = _FakeDB(calls=1, total_tokens=10, cost_usd=1.0)
    with pytest.raises(RateLimitError) as excinfo:
        asyncio.run(check_daily_caps(db, priced, now=now))
    assert excinfo.value.message == DAILY_SPEND_LIMIT_MESSAGE
    assert excinfo.value.headers == {"Retry-After": "64800"}

    # Prices unset: the spend cap is not enforced even if the ledger has cost.
    unpriced = _settings(daily_request_limit=5, daily_token_limit=1000, spend_cap_usd=1.0)
    asyncio.run(check_daily_caps(db, unpriced, now=now))

    # SPEND_CAP_USD=0 disables only the USD cap.
    zero_cap = _settings(
        daily_request_limit=5,
        daily_token_limit=1000,
        spend_cap_usd=0.0,
        price_input_usd_per_1m=1.0,
    )
    asyncio.run(check_daily_caps(db, zero_cap, now=now))

    # Below the cap passes.
    under = _FakeDB(calls=1, total_tokens=10, cost_usd=0.99)
    asyncio.run(check_daily_caps(under, priced, now=now))


def test_caps_fail_closed_when_ledger_is_unreadable() -> None:
    import asyncio

    settings = _settings()
    now = datetime(2026, 1, 1, 6, 0, tzinfo=UTC)
    with pytest.raises(UsageLedgerError) as excinfo:
        asyncio.run(check_daily_caps(None, settings, now=now))
    assert excinfo.value.status_code == 503
    assert excinfo.value.message == LEDGER_UNAVAILABLE_MESSAGE

    with pytest.raises(UsageLedgerError):
        asyncio.run(check_daily_caps(_FakeDB(fail=True), settings, now=now))


# ---------------------------------------------------------------------------
# HTTP: sliding windows
# ---------------------------------------------------------------------------


def test_general_limit_returns_429_with_retry_after() -> None:
    settings = _settings(rate_limit_requests_per_minute=2)
    db = _FakeDB()
    client = _client(settings, db)
    assert client.get("/api/meta").status_code == 200
    assert client.get("/api/meta").status_code == 200
    blocked = client.get("/api/meta")
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": RATE_LIMIT_MESSAGE}
    assert blocked.headers["content-type"].startswith("application/json")
    assert 1 <= _retry_after(blocked) <= 60
    # Health routes are excluded from the general bucket entirely.
    for _ in range(5):
        assert client.get("/api/health/live").status_code == 200
    assert client.get("/api/health").status_code == 200
    # Non-/api paths are also outside the limiter.
    assert client.get("/openapi.json").status_code == 200


def test_general_limit_is_per_client_ip_and_trusts_proxy_only_when_enabled() -> None:
    direct = _settings(rate_limit_requests_per_minute=1, trust_proxy_headers=False)
    client = _client(direct, _FakeDB())
    assert client.get("/api/meta", headers={"X-Forwarded-For": "203.0.113.7"}).status_code == 200
    response = client.get("/api/meta", headers={"X-Forwarded-For": "203.0.113.8"})
    assert response.status_code == 429

    proxied = _settings(
        rate_limit_requests_per_minute=1, trust_proxy_headers=True, auth_enabled=False
    )
    client = _client(proxied, _FakeDB())
    assert client.get("/api/meta", headers={"X-Forwarded-For": "203.0.113.7"}).status_code == 200
    assert client.get("/api/meta", headers={"X-Forwarded-For": "203.0.113.8"}).status_code == 200
    assert client.get("/api/meta", headers={"X-Forwarded-For": "203.0.113.7"}).status_code == 429


def test_login_limit_has_its_own_bucket_and_message() -> None:
    settings = _settings(
        auth_enabled=True,
        demo_access_code=ACCESS_CODE,
        rate_limit_login_per_minute=2,
        rate_limit_requests_per_minute=100,
    )
    client = _client(settings, _FakeDB())
    assert client.post("/api/auth/login", json={"access_code": "wrong"}).status_code == 401
    # GET /api/auth/session is not a login attempt.
    assert client.get("/api/auth/session").status_code == 200
    assert client.post("/api/auth/login", json={"access_code": "wrong"}).status_code == 401
    blocked = client.post("/api/auth/login", json={"access_code": "wrong"})
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": LOGIN_RATE_LIMIT_MESSAGE}
    assert 1 <= _retry_after(blocked) <= 60
    # The general bucket was not exhausted by the login attempts.
    assert client.get("/api/meta").status_code == 200


def test_heavy_routes_share_one_bucket_and_return_429() -> None:
    settings = _settings(
        rate_limit_requests_per_minute=100,
        rate_limit_heavy_per_minute=2,
        daily_request_limit=100,
        daily_token_limit=100_000,
    )
    client = _client(settings, _FakeDB(calls=0))
    first = client.post(HEAVY_PATHS[0], json={})
    assert first.status_code == 422  # passed limits, failed body validation
    second = client.post(HEAVY_PATHS[1], json={})
    assert second.status_code == 422
    blocked = client.post(HEAVY_PATHS[2], json={})
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": RATE_LIMIT_MESSAGE}
    assert 1 <= _retry_after(blocked) <= 60
    # A light POST and GETs are not in the heavy bucket.
    assert client.post("/api/notebooks", json={}).status_code == 422
    assert client.get("/api/meta").status_code == 200


@pytest.mark.parametrize("path", HEAVY_PATHS)
def test_every_heavy_template_is_limited(path: str) -> None:
    settings = _settings(
        rate_limit_requests_per_minute=100,
        rate_limit_heavy_per_minute=1,
        daily_request_limit=100,
        daily_token_limit=100_000,
    )
    client = _client(settings, _FakeDB())
    first = client.post(path, json={})
    assert first.status_code != 429, first.text
    second = client.post(path, json={})
    assert second.status_code == 429
    assert second.json() == {"detail": RATE_LIMIT_MESSAGE}


# ---------------------------------------------------------------------------
# HTTP: daily caps through heavy routes
# ---------------------------------------------------------------------------


def test_daily_request_cap_blocks_heavy_route_with_retry_after() -> None:
    settings = _settings(
        rate_limit_heavy_per_minute=100,
        daily_request_limit=3,
        daily_token_limit=100_000,
    )
    db = _FakeDB(calls=3, total_tokens=0)
    client = _client(settings, db)
    response = client.post(HEAVY_PATHS[1], json={})
    assert response.status_code == 429
    assert response.json() == {"detail": DAILY_REQUEST_LIMIT_MESSAGE}
    assert 1 <= _retry_after(response) <= 86400
    # The cap SQL was queried against today's UTC midnight.
    cap_params = [
        params
        for sql, params in db.executed
        if "FROM provider_calls" in sql and isinstance(params, tuple)
    ]
    assert cap_params
    assert cap_params[0][0].tzinfo is not None


def test_daily_token_cap_blocks_heavy_route() -> None:
    settings = _settings(
        rate_limit_heavy_per_minute=100,
        daily_request_limit=100,
        daily_token_limit=1000,
    )
    client = _client(settings, _FakeDB(calls=1, total_tokens=1000))
    response = client.post(HEAVY_PATHS[0], json={})
    assert response.status_code == 429
    assert response.json() == {"detail": DAILY_TOKEN_LIMIT_MESSAGE}


def test_daily_spend_cap_blocks_heavy_route_when_priced() -> None:
    settings = _settings(
        rate_limit_heavy_per_minute=100,
        daily_request_limit=100,
        daily_token_limit=100_000,
        spend_cap_usd=0.5,
        price_input_usd_per_1m=1.0,
        price_output_usd_per_1m=1.0,
    )
    client = _client(settings, _FakeDB(calls=1, total_tokens=10, cost_usd=0.5))
    response = client.post(HEAVY_PATHS[1], json={})
    assert response.status_code == 429
    assert response.json() == {"detail": DAILY_SPEND_LIMIT_MESSAGE}

    # With prices unset the same ledger row does not trigger the spend cap.
    unpriced = _settings(
        rate_limit_heavy_per_minute=100,
        daily_request_limit=100,
        daily_token_limit=100_000,
        spend_cap_usd=0.5,
    )
    client = _client(unpriced, _FakeDB(calls=1, total_tokens=10, cost_usd=999.0))
    assert client.post(HEAVY_PATHS[1], json={}).status_code == 422


def test_heavy_route_fails_closed_503_when_ledger_unreadable() -> None:
    settings = _settings(
        rate_limit_heavy_per_minute=100,
        daily_request_limit=100,
        daily_token_limit=100_000,
    )
    client = _client(settings, _FakeDB(fail=True))
    response = client.post(HEAVY_PATHS[1], json={})
    assert response.status_code == 503
    assert response.json() == {"detail": LEDGER_UNAVAILABLE_MESSAGE}


def test_caps_apply_only_to_heavy_routes() -> None:
    settings = _settings(
        rate_limit_requests_per_minute=100,
        rate_limit_heavy_per_minute=100,
        daily_request_limit=1,
        daily_token_limit=100_000,
    )
    # Today's ledger is already over the request cap.
    client = _client(settings, _FakeDB(calls=50, total_tokens=10**6))
    assert client.get("/api/meta").status_code == 200
    assert client.post("/api/notebooks", json={}).status_code == 422
    assert client.post(HEAVY_PATHS[0], json={}).status_code == 429


def test_rate_limit_disabled_turns_off_sliding_windows_and_caps() -> None:
    settings = _settings(
        rate_limit_enabled=False,
        rate_limit_requests_per_minute=1,
        rate_limit_heavy_per_minute=1,
        rate_limit_login_per_minute=1,
        daily_request_limit=1,
        daily_token_limit=1000,
    )
    # Even a broken ledger must not block requests when limits are disabled.
    client = _client(settings, _FakeDB(calls=999, total_tokens=10**6, fail=True))
    for _ in range(4):
        assert client.post(HEAVY_PATHS[0], json={}).status_code == 422
        assert client.get("/api/meta").status_code == 200
    # And auth still works when enabled.
    auth_settings = _settings(
        auth_enabled=True,
        demo_access_code=ACCESS_CODE,
        rate_limit_enabled=False,
        rate_limit_login_per_minute=1,
        rate_limit_requests_per_minute=1,
    )
    auth_client = _client(auth_settings, _FakeDB(fail=True))
    for _ in range(3):
        assert auth_client.post("/api/auth/login", json={"access_code": "wrong"}).status_code == 401
    assert auth_client.get("/api/notebooks").status_code == 401


def test_auth_is_checked_before_heavy_bucket_and_caps() -> None:
    settings = _settings(
        auth_enabled=True,
        demo_access_code=ACCESS_CODE,
        rate_limit_heavy_per_minute=1,
        rate_limit_requests_per_minute=100,
        daily_request_limit=100,
        daily_token_limit=100_000,
    )
    db = _FakeDB()
    client = _client(settings, db)
    # Unauthenticated heavy request: 401 (no heavy hit, no ledger read).
    assert client.post(HEAVY_PATHS[0], json={}).status_code == 401
    assert not [sql for sql, _ in db.executed if "FROM provider_calls" in sql]
    # The heavy bucket is untouched, so an authenticated request still passes.
    from app.security.tokens import issue_token

    token = issue_token(settings).token
    headers = {"Authorization": f"Bearer {token}"}
    first = client.post(HEAVY_PATHS[0], json={}, headers=headers)
    assert first.status_code == 422
    second = client.post(HEAVY_PATHS[0], json={}, headers=headers)
    assert second.status_code == 429
    assert second.json() == {"detail": RATE_LIMIT_MESSAGE}


def test_429_responses_are_not_recorded_as_errors(capsys: pytest.CaptureFixture[str]) -> None:
    settings = _settings(rate_limit_requests_per_minute=1, observability_enabled=False)
    client = _client(settings, _FakeDB())
    assert client.get("/api/meta").status_code == 200
    blocked = client.get("/api/meta")
    assert blocked.status_code == 429
    output = capsys.readouterr().out
    assert '"event":"http_request"' in output
    assert '"status":429' in output
    assert '"event":"app_error"' not in output
    assert RATE_LIMIT_MESSAGE not in output


def test_retry_after_matches_utc_midnight_with_injected_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.observability.limits as limits_module

    real_now = datetime(2026, 1, 1, 23, 59, 50, tzinfo=UTC)
    monkeypatch.setattr(limits_module, "as_utc", lambda now=None: real_now)
    settings = _settings(
        rate_limit_requests_per_minute=100,
        rate_limit_heavy_per_minute=100,
        daily_request_limit=1,
        daily_token_limit=100_000,
    )
    client = _client(settings, _FakeDB(calls=1))
    response = client.post(HEAVY_PATHS[0], json={})
    assert response.status_code == 429
    assert response.headers["retry-after"] == "10"
    assert response.json() == {"detail": DAILY_REQUEST_LIMIT_MESSAGE}
