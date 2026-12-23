"""Authentication routes for the single-user demo.

``POST /api/auth/login`` exchanges the demo access code for a stateless HMAC
bearer token; ``GET /api/auth/session`` reports whether the caller presents a
valid token; ``POST /api/auth/logout`` is a stateless no-op (the web app clears
its cookie; the token simply expires after its TTL).

The access code and tokens are never logged or echoed back. Login is public
and rate-limited by the M3 middleware (login bucket).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, field_validator

from app.api.deps import get_app_settings
from app.config import Settings
from app.errors import AuthenticationError, BadRequestError
from app.security.tokens import (
    SUBJECT,
    TokenError,
    issue_token,
    parse_bearer,
    verify_access_code,
    verify_token,
)
from app.serializers import iso

router = APIRouter(prefix="/api/auth", tags=["auth"])

SettingsDep = Annotated[Settings, Depends(get_app_settings)]


class LoginRequest(BaseModel):
    """Body for ``POST /api/auth/login``; blank codes are rejected with 422."""

    access_code: str = Field(min_length=1, max_length=512)

    @field_validator("access_code")
    @classmethod
    def _strip_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("access code must not be blank")
        return stripped


@router.post("/login")
async def login(
    payload: LoginRequest, settings: SettingsDep, response: Response
) -> dict[str, object]:
    """Exchange the configured demo access code for a bearer token."""
    if not settings.auth_enabled:
        raise BadRequestError("Authentication is not enabled.")
    if not verify_access_code(payload.access_code, settings):
        raise AuthenticationError("Invalid access code.")
    issued = issue_token(settings)
    response.headers["Cache-Control"] = "no-store"
    return {
        "token": issued.token,
        "subject": issued.subject,
        "expires_at": iso(issued.expires_at),
        "ttl_seconds": issued.ttl_seconds,
    }


@router.get("/session")
async def session(request: Request, settings: SettingsDep, response: Response) -> dict[str, object]:
    """Report auth configuration and whether the caller's bearer token is valid."""
    response.headers["Cache-Control"] = "no-store"
    if not settings.auth_enabled:
        return {"auth_enabled": False, "authenticated": False}
    token = parse_bearer(request.headers.get("authorization"))
    if token is None:
        return {"auth_enabled": True, "authenticated": False}
    try:
        claims = verify_token(token, settings)
    except TokenError:
        return {"auth_enabled": True, "authenticated": False}
    return {
        "auth_enabled": True,
        "authenticated": True,
        "subject": claims.subject or SUBJECT,
        "expires_at": iso(claims.expires_at),
    }


@router.post("/logout")
async def logout(response: Response) -> dict[str, object]:
    """Stateless logout: always succeeds; the token expires by TTL."""
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}
