"""Offline tests for the M3 stateless HMAC bearer auth (spec §3).

No network, no database, no real provider: the app is exercised through
FastAPI's TestClient with the dependency overrides used by the other offline
API tests.
"""

from __future__ import annotations

import base64
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_app_settings, get_database, get_provider
from app.config import Settings
from app.errors import NotFoundError
from app.main import create_app
from app.providers.demo import DemoProvider
from app.security.tokens import (
    TokenError,
    issue_token,
    parse_bearer,
    signing_secret,
    validate_auth_configuration,
    verify_access_code,
    verify_token,
)

DATABASE_URL = "postgresql://tester:secret-password@127.0.0.1:1/studyloop"
ACCESS_CODE = "studyloop-demo"
MISSING_NOTEBOOK = "00000000-0000-0000-0000-0000000000a1"


class _FailingConnection:
    async def __aenter__(self) -> None:
        raise NotFoundError("Notebook not found.")

    async def __aexit__(self, *args: object) -> bool:
        return False


class _NotFoundDatabase:
    def connection(self) -> _FailingConnection:
        return _FailingConnection()

    async def ping(self) -> bool:
        return True


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url": DATABASE_URL,
        "llm_provider": "demo",
        "rate_limit_enabled": False,
    }
    base.update(overrides)
    return Settings(**base)


def _client(settings: Settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_provider] = lambda: DemoProvider()
    app.dependency_overrides[get_database] = lambda: _NotFoundDatabase()
    return TestClient(app)


def _auth_settings(**overrides: object) -> Settings:
    overrides.setdefault("auth_enabled", True)
    overrides.setdefault("demo_access_code", ACCESS_CODE)
    return _settings(**overrides)


def _token_settings(**overrides: object) -> Settings:
    overrides.setdefault("demo_access_code", ACCESS_CODE)
    return _settings(**overrides)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


# ---------------------------------------------------------------------------
# Token primitives
# ---------------------------------------------------------------------------


def test_issue_and_verify_roundtrip() -> None:
    settings = _token_settings()
    issued = issue_token(settings, now=1_700_000_000)
    assert issued.subject == "demo"
    assert issued.ttl_seconds == 86400
    assert issued.expires_at == datetime.fromtimestamp(1_700_000_000 + 86400, tz=UTC)
    assert issued.token.count(".") == 1
    assert issued.token.isascii()
    assert ACCESS_CODE not in issued.token

    claims = verify_token(issued.token, settings, now=1_700_000_100)
    assert claims.subject == "demo"
    assert claims.issued_at == datetime.fromtimestamp(1_700_000_000, tz=UTC)
    assert claims.expires_at == issued.expires_at


def test_custom_subject_and_ttl_are_signed() -> None:
    settings = _token_settings(session_ttl_seconds=600)
    issued = issue_token(settings, now=1_000, subject="demo")
    assert issued.ttl_seconds == 600
    claims = verify_token(issued.token, settings, now=1_500)
    assert claims.subject == "demo"
    with pytest.raises(TokenError, match="expired"):
        verify_token(issued.token, settings, now=1_600)


def test_expired_token_is_rejected() -> None:
    settings = _token_settings()
    issued = issue_token(settings, now=2_000)
    assert verify_token(issued.token, settings, now=2_000 + 86_399).subject == "demo"
    with pytest.raises(TokenError, match="expired"):
        verify_token(issued.token, settings, now=2_000 + 86_400)
    with pytest.raises(TokenError, match="expired"):
        verify_token(issued.token, settings, now=2_000 + 90_000)


def test_future_issued_at_is_rejected() -> None:
    settings = _token_settings()
    issued = issue_token(settings, now=10_000)
    with pytest.raises(TokenError, match="not yet valid"):
        verify_token(issued.token, settings, now=10_000 - 3600)


def test_tampered_payload_or_signature_is_rejected() -> None:
    settings = _token_settings()
    issued = issue_token(settings, now=1_700_000_000)
    payload_b64, signature_b64 = issued.token.split(".")

    payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=="))
    payload["sub"] = "admin"
    forged_payload = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    with pytest.raises(TokenError, match="signature"):
        verify_token(f"{forged_payload}.{signature_b64}", settings)

    forged_signature = _b64(b"\x00" * 32)
    with pytest.raises(TokenError, match="signature"):
        verify_token(f"{payload_b64}.{forged_signature}", settings)

    with pytest.raises(TokenError):
        verify_token(f"{payload_b64}.{signature_b64}.extra", settings)
    with pytest.raises(TokenError):
        verify_token("not-a-token", settings)
    with pytest.raises(TokenError):
        verify_token("a.b", settings)
    with pytest.raises(TokenError):
        verify_token("", settings)
    with pytest.raises(TokenError):
        verify_token(None, settings)  # type: ignore[arg-type]
    with pytest.raises(TokenError):
        verify_token(f"{payload_b64}.!!!", settings)
    with pytest.raises(TokenError):
        verify_token(f"{'é'}.{signature_b64}", settings)
    with pytest.raises(TokenError):
        verify_token("x" * 5000, settings)


def test_token_payload_validation() -> None:
    settings = _token_settings()
    secret = signing_secret(settings)
    assert secret is not None

    def _signed(payload: object) -> str:
        raw = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        signature = (
            __import__("hmac")
            .new(secret.encode("utf-8"), raw.encode("ascii"), __import__("hashlib").sha256)
            .digest()
        )
        return f"{raw}.{_b64(signature)}"

    with pytest.raises(TokenError):
        verify_token(_signed(["not", "a", "dict"]), settings, now=100)
    with pytest.raises(TokenError):
        verify_token(_signed({"sub": "", "iat": 1, "exp": 100}), settings, now=50)
    with pytest.raises(TokenError):
        verify_token(_signed({"sub": "demo", "iat": "1", "exp": 100}), settings, now=50)
    with pytest.raises(TokenError):
        verify_token(_signed({"sub": "demo", "iat": True, "exp": 100}), settings, now=50)
    with pytest.raises(TokenError):
        verify_token(_signed({"sub": "demo", "iat": 100, "exp": 100}), settings, now=50)
    with pytest.raises(TokenError):
        verify_token(_signed({"sub": "demo", "iat": 1, "exp": 100}), settings, now=None)


def test_signing_secret_prefers_session_secret_and_rotates_with_access_code() -> None:
    derived = _token_settings()
    manual = _token_settings(session_secret="explicit-session-secret")
    assert signing_secret(derived) != signing_secret(manual)
    assert signing_secret(manual) == "explicit-session-secret"

    token_from_derived = issue_token(derived, now=500)
    with pytest.raises(TokenError):
        verify_token(token_from_derived.token, manual, now=600)

    token_from_manual = issue_token(manual, now=500)
    assert verify_token(token_from_manual.token, manual, now=600).subject == "demo"
    with pytest.raises(TokenError):
        verify_token(token_from_manual.token, derived, now=600)

    rotated = _token_settings(demo_access_code="another-access-code")
    with pytest.raises(TokenError):
        verify_token(token_from_derived.token, rotated, now=600)


def test_issue_requires_a_configured_access_code() -> None:
    settings = _token_settings()
    assert verify_access_code(ACCESS_CODE, settings) is True
    assert verify_access_code("wrong", settings) is False
    assert verify_access_code("", settings) is False

    unconfigured = _settings(auth_enabled=True, demo_access_code="   ")
    assert signing_secret(unconfigured) is None
    with pytest.raises(ValueError, match="DEMO_ACCESS_CODE"):
        issue_token(unconfigured)
    with pytest.raises(TokenError):
        verify_token("a.b", unconfigured)


def test_parse_bearer() -> None:
    assert parse_bearer("Bearer abc.def") == "abc.def"
    assert parse_bearer("bearer   abc.def  ") == "abc.def"
    assert parse_bearer("Bearer") is None
    assert parse_bearer("Bearer    ") is None
    assert parse_bearer("Basic dXNlcjpwYXNz") is None
    assert parse_bearer("") is None
    assert parse_bearer(None) is None
    assert parse_bearer("Token abc") is None


def test_create_app_fails_closed_when_auth_enabled_without_access_code() -> None:
    with pytest.raises(ValueError, match="AUTH_ENABLED requires DEMO_ACCESS_CODE"):
        create_app(_settings(auth_enabled=True))
    with pytest.raises(ValueError, match="AUTH_ENABLED requires DEMO_ACCESS_CODE"):
        create_app(_settings(auth_enabled=True, demo_access_code="   "))
    with pytest.raises(ValueError, match="AUTH_ENABLED requires DEMO_ACCESS_CODE"):
        validate_auth_configuration(_settings(auth_enabled=True))

    # Auth disabled without a code is the local default and must boot.
    app = create_app(_settings())
    assert app is not None


# ---------------------------------------------------------------------------
# HTTP endpoints (auth disabled)
# ---------------------------------------------------------------------------


def test_auth_disabled_endpoints_and_protected_routes() -> None:
    client = _client(_settings())

    login = client.post("/api/auth/login", json={"access_code": ACCESS_CODE})
    assert login.status_code == 400
    assert login.json() == {"detail": "Authentication is not enabled."}

    session = client.get("/api/auth/session")
    assert session.status_code == 200
    assert session.json() == {"auth_enabled": False, "authenticated": False}

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 200
    assert logout.json() == {"ok": True}

    # No bearer token is required for protected routes when auth is off.
    reached = client.get(f"/api/notebooks/{MISSING_NOTEBOOK}")
    assert reached.status_code == 404
    assert reached.json() == {"detail": "Notebook not found."}

    meta = client.get("/api/meta")
    assert meta.json()["auth"] == {"enabled": False}


# ---------------------------------------------------------------------------
# HTTP endpoints (auth enabled)
# ---------------------------------------------------------------------------


def test_public_paths_are_reachable_without_a_token() -> None:
    client = _client(_auth_settings())
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health/live").status_code == 200
    assert client.get("/api/meta").json()["auth"] == {"enabled": True}
    assert client.get("/api/auth/session").json() == {
        "auth_enabled": True,
        "authenticated": False,
    }
    assert client.post("/api/auth/logout").json() == {"ok": True}
    # Login is public: a wrong code returns the credential error, not the
    # missing-token error.
    wrong = client.post("/api/auth/login", json={"access_code": "not-the-code"})
    assert wrong.status_code == 401
    assert wrong.json() == {"detail": "Invalid access code."}

    # Non-/api paths (docs, openapi) are outside the bearer gate.
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("GET", "/api/notebooks", None),
        ("POST", "/api/notebooks", {"title": "itest"}),
        ("GET", f"/api/notebooks/{MISSING_NOTEBOOK}", None),
        ("POST", f"/api/notebooks/{MISSING_NOTEBOOK}/chat", {"query": "hi"}),
        ("GET", f"/api/notebooks/{MISSING_NOTEBOOK}/agent/runs", None),
        ("GET", "/api/observability/summary", None),
    ],
)
def test_protected_routes_require_a_valid_bearer(
    method: str, path: str, payload: dict[str, object] | None
) -> None:
    client = _client(_auth_settings())
    response = client.request(method, path, json=payload)
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required."}
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.headers["x-request-id"]


@pytest.mark.parametrize(
    "authorization",
    [
        "",
        "Bearer",
        "Bearer ",
        "Bearer garbage",
        "Bearer a.b",
        "Basic dXNlcjpwYXNz",
        "Token abc.def",
        "Bearer a.b.c",
    ],
)
def test_invalid_authorization_headers_are_rejected(authorization: str) -> None:
    client = _client(_auth_settings())
    headers = {"Authorization": authorization} if authorization else {}
    response = client.get(f"/api/notebooks/{MISSING_NOTEBOOK}", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required."}


def test_valid_token_passes_the_auth_gate() -> None:
    settings = _auth_settings()
    client = _client(settings)
    token = issue_token(settings).token
    for headers in (_bearer(token), {"Authorization": f"bearer {token}"}):
        response = client.get(f"/api/notebooks/{MISSING_NOTEBOOK}", headers=headers)
        # Reached the handler (fake DB raises NotFoundError) instead of 401.
        assert response.status_code == 404
        assert response.json() == {"detail": "Notebook not found."}


def test_expired_tampered_and_foreign_tokens_are_rejected() -> None:
    settings = _auth_settings(session_ttl_seconds=300)
    client = _client(settings)

    expired = issue_token(settings, now=time.time() - 400).token
    assert client.get("/api/notebooks", headers=_bearer(expired)).status_code == 401

    tampered = issue_token(settings).token
    payload_b64, signature_b64 = tampered.split(".")
    bad_signature = _b64(b"\x01" * 32)
    response = client.get("/api/notebooks", headers=_bearer(f"{payload_b64}.{bad_signature}"))
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required."}

    other_settings = _settings(auth_enabled=True, demo_access_code="other-code")
    foreign = issue_token(other_settings).token
    assert client.get("/api/notebooks", headers=_bearer(foreign)).status_code == 401


def test_cookie_or_query_token_is_not_accepted() -> None:
    settings = _auth_settings()
    client = _client(settings)
    token = issue_token(settings).token
    response = client.get(
        f"/api/notebooks/{MISSING_NOTEBOOK}",
        headers={"Cookie": f"studyloop_session={token}"},
    )
    assert response.status_code == 401
    assert client.get(f"/api/notebooks/{MISSING_NOTEBOOK}?token={token}").status_code == 401


def test_login_issues_token_and_session_reports_it() -> None:
    settings = _auth_settings()
    client = _client(settings)
    response = client.post("/api/auth/login", json={"access_code": ACCESS_CODE})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"token", "subject", "expires_at", "ttl_seconds"}
    assert body["subject"] == "demo"
    assert body["ttl_seconds"] == settings.session_ttl_seconds
    assert body["token"].count(".") == 1
    assert ACCESS_CODE not in body["token"]

    expires_at = datetime.fromisoformat(body["expires_at"])
    assert expires_at.tzinfo is not None
    assert expires_at == datetime.fromtimestamp(
        int(expires_at.timestamp()), tz=UTC
    )  # whole seconds
    claims = verify_token(body["token"], settings)
    assert claims.expires_at == expires_at

    session = client.get("/api/auth/session", headers=_bearer(body["token"]))
    assert session.status_code == 200
    assert session.headers["cache-control"] == "no-store"
    assert session.json() == {
        "auth_enabled": True,
        "authenticated": True,
        "subject": "demo",
        "expires_at": body["expires_at"],
    }

    # Garbage or expired tokens are simply "not authenticated" on /session.
    not_auth = client.get("/api/auth/session", headers=_bearer("garbage"))
    assert not_auth.status_code == 200
    assert not_auth.json() == {"auth_enabled": True, "authenticated": False}
    expired = issue_token(settings, now=time.time() - settings.session_ttl_seconds - 10).token
    expired_session = client.get("/api/auth/session", headers=_bearer(expired))
    assert expired_session.json() == {"auth_enabled": True, "authenticated": False}


def test_login_accepts_surrounding_whitespace_and_rejects_blank() -> None:
    settings = _auth_settings()
    client = _client(settings)
    padded = client.post("/api/auth/login", json={"access_code": f"  {ACCESS_CODE}  "})
    assert padded.status_code == 200
    assert client.post("/api/auth/login", json={"access_code": "   "}).status_code == 422
    assert client.post("/api/auth/login", json={}).status_code == 422
    assert client.post("/api/auth/login", json={"access_code": 123}).status_code == 422


def test_login_and_auth_errors_never_log_tokens_or_codes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = _auth_settings()
    client = _client(settings)
    wrong_code = "wrong-code-do-not-log"
    wrong = client.post("/api/auth/login", json={"access_code": wrong_code})
    assert wrong.status_code == 401
    ok = client.post("/api/auth/login", json={"access_code": ACCESS_CODE})
    assert ok.status_code == 200
    token = ok.json()["token"]
    client.get(f"/api/notebooks/{MISSING_NOTEBOOK}", headers=_bearer(token))
    client.get("/api/notebooks", headers=_bearer("invalid-token-value"))

    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "http_request" in output
    assert ACCESS_CODE not in output
    assert wrong_code not in output
    assert token not in output
    assert "invalid-token-value" not in output
    assert "secret-password" not in output


def test_logout_is_public_and_stateless() -> None:
    settings = _auth_settings()
    client = _client(settings)
    token = issue_token(settings).token
    response = client.post("/api/auth/logout", headers=_bearer(token))
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"ok": True}
    # Stateless logout does not revoke the token server-side; it expires by TTL.
    assert (
        client.get(f"/api/notebooks/{MISSING_NOTEBOOK}", headers=_bearer(token)).status_code == 404
    )


def test_rotating_access_code_invalidates_existing_tokens() -> None:
    old_settings = _auth_settings()
    token = issue_token(old_settings, now=time.time()).token
    new_client = _client(_settings(auth_enabled=True, demo_access_code="rotated-code-2026"))
    response = new_client.get(f"/api/notebooks/{MISSING_NOTEBOOK}", headers=_bearer(token))
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required."}
    login = new_client.post("/api/auth/login", json={"access_code": "rotated-code-2026"})
    assert login.status_code == 200


def test_auth_enabled_default_ttl_is_one_day() -> None:
    settings = _auth_settings()
    before = datetime.now(UTC)
    issued = issue_token(settings)
    after = datetime.now(UTC)
    assert issued.ttl_seconds == 86400
    assert before - timedelta(seconds=1) + timedelta(days=1) <= issued.expires_at
    assert issued.expires_at <= after + timedelta(days=1)
