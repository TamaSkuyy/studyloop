"""One outer ASGI middleware for the M3 demo surface.

Responsibilities, in request order:

1. Set request-scoped contextvars (``request_id``, route-template ``endpoint``,
   ``notebook_id``) so provider metering can attach them.
2. Sliding-window limits: login bucket (``POST /api/auth/login``), general
   bucket (all ``/api/*`` except health), heavy bucket (provider-calling
   routes) with ``Retry-After``.
3. Bearer auth when ``AUTH_ENABLED=true``; public paths are health, meta, and
   the auth endpoints. Tokens are never read from cookies and never logged.
4. Daily UTC caps for heavy routes, checked against ``provider_calls`` and
   fail-closed (503) if the ledger cannot be read.
5. ServiceError + unhandled exception rendering as JSON (no traceback or
   secrets in the response), plus one ``request_events`` row and structured
   ``http_request``/``app_error`` log lines per ``/api/*`` request (health
   excluded).

``RATE_LIMIT_ENABLED=false`` disables the whole limiting layer (sliding
windows *and* daily caps) and is intended for local development/tests only;
auth stays on when enabled. Compose defaults it to true.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.errors import AuthenticationError, RateLimitError, ServiceError
from app.observability.context import endpoint_var, notebook_id_var, request_id_var
from app.observability.events import record_request_event
from app.observability.limits import (
    LOGIN_RATE_LIMIT_MESSAGE,
    RATE_LIMIT_MESSAGE,
    check_daily_caps,
)
from app.observability.logging import log_event
from app.observability.redaction import sanitize_exception, sanitize_text
from app.security.rate_limit import SlidingWindowLimiter
from app.security.tokens import TokenError, parse_bearer, verify_token

# Provider-calling routes (exact method + route template). Any path segment
# works for the UUID placeholders: the router treats ``{notebook_id}`` as a
# template segment, so matching by template is equivalent to normalizing UUIDs.
HEAVY_TEMPLATES = frozenset(
    {
        "/api/notebooks/{notebook_id}/sources",
        "/api/notebooks/{notebook_id}/chat",
        "/api/notebooks/{notebook_id}/quizzes",
        "/api/notebooks/{notebook_id}/flashcards",
        "/api/notebooks/{notebook_id}/quizzes/{quiz_id}/grade",
        "/api/notebooks/{notebook_id}/agent/chat",
    }
)
LOGIN_TEMPLATE = "/api/auth/login"
PUBLIC_TEMPLATES = frozenset(
    {
        "/api/meta",
        "/api/auth/login",
        "/api/auth/session",
        "/api/auth/logout",
    }
)
_HEALTH_PREFIX = "/api/health"
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_NOTEBOOK_PATH_RE = re.compile(r"^/api/notebooks/([^/]+)")
_JSON_HEADERS = ((b"content-type", b"application/json"),)


@dataclass(frozen=True)
class RouteTemplate:
    """One API route's template, compiled path regex, and allowed methods."""

    template: str
    pattern: re.Pattern[str]
    methods: frozenset[str]


def route_templates_from_app(app: Any) -> tuple[RouteTemplate, ...]:
    """Collect the API route templates from a FastAPI app (call after includes)."""
    from fastapi.routing import APIRoute

    templates: list[RouteTemplate] = []

    def _collect(routes: Any) -> None:
        for route in routes:
            if isinstance(route, APIRoute):
                templates.append(
                    RouteTemplate(
                        template=route.path,
                        pattern=route.path_regex,
                        methods=frozenset(route.methods or ()),
                    )
                )
                continue
            # Recent FastAPI keeps included routers nested instead of flattening
            # them into ``app.routes``; their routes already carry full paths.
            inner = getattr(route, "original_router", None)
            if inner is not None:
                _collect(getattr(inner, "routes", ()))
                continue
            nested = getattr(route, "routes", None)
            if nested:
                _collect(nested)

    _collect(getattr(app, "routes", ()))
    return tuple(templates)


def match_route_template(path: str, templates: Sequence[RouteTemplate]) -> str | None:
    """Return the route template whose path regex matches ``path``, if any."""
    for route in templates:
        if route.pattern.match(path):
            return route.template
    return None


def normalize_path(path: str) -> str:
    """Fallback route label for unmatched paths: UUID segments become ``{id}``."""
    segments = path.split("/")
    normalized = "/".join("{id}" if _UUID_RE.match(segment) else segment for segment in segments)
    return normalized[:200]


def notebook_id_from_path(path: str) -> str | None:
    """Parse ``/api/notebooks/{notebook_id}/...`` into a canonical UUID string."""
    match = _NOTEBOOK_PATH_RE.match(path)
    if match is None:
        return None
    try:
        return str(UUID(match.group(1)))
    except ValueError:
        return None


def client_ip_from_scope(scope: Scope, trust_proxy_headers: bool) -> str:
    """First ``X-Forwarded-For`` hop when trusted, else the socket peer."""
    headers = scope.get("headers") or []
    if trust_proxy_headers:
        for name, value in headers:
            if name.lower() == b"x-forwarded-for":
                first = value.decode("latin-1").split(",")[0].strip()
                if first:
                    return first[:100]
                break
    client = scope.get("client")
    if client:
        return str(client[0])[:100]
    return "unknown"


def _authorization_header(scope: Scope) -> str | None:
    for name, value in scope.get("headers") or []:
        if name.lower() == b"authorization":
            return value.decode("latin-1")
    return None


def _app_database(scope: Scope) -> Any:
    app = scope.get("app")
    state = getattr(app, "state", None)
    return getattr(state, "db", None) if state is not None else None


async def _send_json(
    send: Send,
    status: int,
    payload: Mapping[str, Any],
    *,
    headers: Mapping[str, str] | None = None,
) -> None:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    raw_headers = [*_JSON_HEADERS, (b"content-length", str(len(body)).encode("ascii"))]
    for name, value in (headers or {}).items():
        raw_headers.append((name.lower().encode("latin-1"), str(value).encode("latin-1")))
    await send({"type": "http.response.start", "status": int(status), "headers": raw_headers})
    await send({"type": "http.response.body", "body": body})


class M3Middleware:
    """Outer ASGI middleware implementing M3 auth, limits, and observability."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: Settings,
        route_templates: Sequence[RouteTemplate] = (),
    ) -> None:
        self.app = app
        self.settings = settings
        self.route_templates = tuple(route_templates)
        self.limiter = SlidingWindowLimiter()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        settings = self.settings
        method = str(scope.get("method") or "GET").upper()
        path = str(scope.get("path") or "/")
        request_id = str(uuid4())
        client_ip = client_ip_from_scope(scope, settings.trust_proxy_headers)
        template = match_route_template(path, self.route_templates)
        route = template or normalize_path(path)
        is_api = path == "/api" or path.startswith("/api/")
        is_health = path == _HEALTH_PREFIX or path.startswith(_HEALTH_PREFIX + "/")
        is_login = method == "POST" and template == LOGIN_TEMPLATE
        is_heavy = method == "POST" and template in HEAVY_TEMPLATES
        is_public = (not is_api) or is_health or (template in PUBLIC_TEMPLATES)

        started = time.perf_counter()
        state: dict[str, Any] = {"started": False, "status": None}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                state["started"] = True
                state["status"] = int(message["status"])
                headers = list(message.get("headers") or [])
                if not any(name.lower() == b"x-request-id" for name, _ in headers):
                    headers.append((b"x-request-id", request_id.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        request_token = request_id_var.set(request_id)
        endpoint_token = endpoint_var.set(route)
        notebook_token = notebook_id_var.set(notebook_id_from_path(path))
        try:
            error_code: str | None = None
            error_type: str | None = None
            error_message: str | None = None
            pending: BaseException | None = None
            try:
                if is_api and not is_health:
                    await self._preflight(
                        scope,
                        ip=client_ip,
                        is_login=is_login,
                        is_heavy=is_heavy,
                        is_public=is_public,
                    )
                await self.app(scope, receive, send_wrapper)
            except ServiceError as exc:
                status = int(exc.status_code)
                if status >= 500:
                    error_code = type(exc).__name__
                    error_type = type(exc).__name__
                    error_message = sanitize_text(exc.message, settings)
                if state["started"]:
                    state["status"] = status
                    pending = exc
                else:
                    headers = dict(getattr(exc, "headers", None) or {})
                    if status == 401:
                        headers.setdefault("WWW-Authenticate", "Bearer")
                    await _send_json(
                        send_wrapper,
                        status,
                        {"detail": exc.message},
                        headers=headers,
                    )
            except Exception as exc:
                error_code = "InternalServerError"
                error_type = type(exc).__name__
                error_message = sanitize_exception(exc, settings)
                if state["started"]:
                    state["status"] = 500
                    pending = exc
                else:
                    await _send_json(send_wrapper, 500, {"detail": "Internal server error."})

            status = int(state["status"]) if state["status"] is not None else 500
            latency_ms = int(round((time.perf_counter() - started) * 1000))
            if is_api and not is_health:
                if error_code is not None:
                    log_event(
                        "app_error",
                        level="error",
                        request_id=request_id,
                        route=route,
                        status=status,
                        code=error_code,
                        error_type=error_type or error_code,
                        message=error_message or "",
                    )
                log_event(
                    "http_request",
                    level="error" if status >= 500 else ("warning" if status >= 400 else "info"),
                    request_id=request_id,
                    method=method,
                    route=route,
                    status=status,
                    latency_ms=latency_ms,
                    client_ip=client_ip,
                )
                await record_request_event(
                    _app_database(scope),
                    settings,
                    request_id=request_id,
                    method=method,
                    path=path,
                    route=route,
                    status=status,
                    latency_ms=latency_ms,
                    error_code=error_code,
                    error_message=error_message,
                    client_ip=client_ip,
                )
            if pending is not None:
                raise pending
        finally:
            request_id_var.reset(request_token)
            endpoint_var.reset(endpoint_token)
            notebook_id_var.reset(notebook_token)

    async def _preflight(
        self,
        scope: Scope,
        *,
        ip: str,
        is_login: bool,
        is_heavy: bool,
        is_public: bool,
    ) -> None:
        """Apply sliding windows, bearer auth, heavy bucket, and daily caps."""
        settings = self.settings
        if settings.rate_limit_enabled:
            if is_login:
                retry_after = self.limiter.check("login", ip, settings.rate_limit_login_per_minute)
                if retry_after is not None:
                    raise RateLimitError(
                        LOGIN_RATE_LIMIT_MESSAGE,
                        headers={"Retry-After": str(retry_after)},
                    )
            retry_after = self.limiter.check("general", ip, settings.rate_limit_requests_per_minute)
            if retry_after is not None:
                raise RateLimitError(RATE_LIMIT_MESSAGE, headers={"Retry-After": str(retry_after)})
        if settings.auth_enabled and not is_public:
            token = parse_bearer(_authorization_header(scope))
            if token is None:
                raise AuthenticationError("Authentication required.")
            try:
                verify_token(token, settings)
            except TokenError as exc:
                raise AuthenticationError("Authentication required.") from exc
        if is_heavy and settings.rate_limit_enabled:
            retry_after = self.limiter.check("heavy", ip, settings.rate_limit_heavy_per_minute)
            if retry_after is not None:
                raise RateLimitError(RATE_LIMIT_MESSAGE, headers={"Retry-After": str(retry_after)})
            await check_daily_caps(_app_database(scope), settings)
