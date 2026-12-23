"""Stateless HMAC-SHA256 bearer tokens for the single-user demo.

Token format: ``base64url(payload_json) + "." + base64url(hmac_sha256(secret,
payload_b64))`` where the payload is ``{"sub": "demo", "iat": <unix>, "exp":
<unix>}``. Verification uses :func:`hmac.compare_digest` and rejects
malformed, forged, and expired tokens. The clock is injectable for tests.

Signing secret: ``secret_value(settings.session_secret)`` when set, otherwise
``sha256("studyloop-session:" + access_code).hexdigest()``. If auth is enabled
without an access code the app refuses to start (fail closed).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from app.config import Settings, secret_value

SUBJECT = "demo"
_SECRET_CONTEXT = "studyloop-session:"
_MAX_TOKEN_LENGTH = 4096
_FUTURE_IAT_SKEW_SECONDS = 60


class TokenError(ValueError):
    """The bearer token is missing, malformed, forged, or expired."""


@dataclass(frozen=True)
class IssuedToken:
    """A freshly signed session token and its public metadata."""

    token: str
    subject: str
    expires_at: datetime
    ttl_seconds: int


@dataclass(frozen=True)
class TokenClaims:
    """Verified claims extracted from a valid bearer token."""

    subject: str
    issued_at: datetime
    expires_at: datetime


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    if not text or not text.isascii():
        raise TokenError("invalid token encoding")
    padded = text + "=" * (-len(text) % 4)
    try:
        return base64.b64decode(padded, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise TokenError("invalid token encoding") from exc


def _as_epoch(now: float | datetime | None) -> float:
    if now is None:
        return time.time()
    if isinstance(now, datetime):
        value = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
        return value.timestamp()
    return float(now)


def signing_secret(settings: Settings) -> str | None:
    """Return the HMAC key: explicit ``SESSION_SECRET`` or a code-derived key."""
    explicit = secret_value(settings.session_secret)
    if explicit is not None:
        return explicit
    access_code = secret_value(settings.demo_access_code)
    if access_code is None:
        return None
    return hashlib.sha256((_SECRET_CONTEXT + access_code).encode("utf-8")).hexdigest()


def validate_auth_configuration(settings: Settings) -> None:
    """Fail closed at app creation when auth is enabled without an access code."""
    if secret_value(settings.demo_access_code) is None:
        raise ValueError("AUTH_ENABLED requires DEMO_ACCESS_CODE")


def verify_access_code(candidate: str, settings: Settings) -> bool:
    """Constant-time comparison of a submitted access code with the configured one."""
    configured = secret_value(settings.demo_access_code)
    if configured is None:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), configured.encode("utf-8"))


def parse_bearer(header: str | None) -> str | None:
    """Extract the token from an ``Authorization: Bearer <token>`` header."""
    if not header:
        return None
    scheme, _, rest = header.partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = rest.strip()
    return token or None


def issue_token(
    settings: Settings,
    *,
    now: float | datetime | None = None,
    subject: str = SUBJECT,
) -> IssuedToken:
    """Sign a new bearer token for ``subject`` (always ``demo`` in this app)."""
    secret = signing_secret(settings)
    if secret is None:
        raise ValueError("AUTH_ENABLED requires DEMO_ACCESS_CODE")
    issued_epoch = _as_epoch(now)
    iat = int(issued_epoch)
    exp = iat + int(settings.session_ttl_seconds)
    payload = {"sub": subject, "iat": iat, "exp": exp}
    payload_b64 = _b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    return IssuedToken(
        token=f"{payload_b64}.{_b64encode(signature)}",
        subject=subject,
        expires_at=datetime.fromtimestamp(exp, tz=UTC),
        ttl_seconds=int(settings.session_ttl_seconds),
    )


def verify_token(
    token: str | None,
    settings: Settings,
    *,
    now: float | datetime | None = None,
) -> TokenClaims:
    """Verify signature and expiry; raise :class:`TokenError` when invalid."""
    secret = signing_secret(settings)
    if secret is None:
        raise TokenError("authentication is not configured")
    if (
        not isinstance(token, str)
        or not token
        or len(token) > _MAX_TOKEN_LENGTH
        or not token.isascii()
    ):
        raise TokenError("invalid token")
    parts = token.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise TokenError("invalid token")
    payload_b64, signature_b64 = parts
    expected = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    try:
        provided = _b64decode(signature_b64)
    except TokenError as exc:
        raise TokenError("invalid token") from exc
    if not hmac.compare_digest(expected, provided):
        raise TokenError("invalid token signature")
    raw_payload = _b64decode(payload_b64)
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TokenError("invalid token payload") from exc
    if not isinstance(payload, dict):
        raise TokenError("invalid token payload")

    subject = payload.get("sub")
    iat_raw = payload.get("iat")
    exp_raw = payload.get("exp")
    if not isinstance(subject, str) or not subject.strip():
        raise TokenError("invalid token subject")
    if isinstance(iat_raw, bool) or not isinstance(iat_raw, (int, float)):
        raise TokenError("invalid token payload")
    if isinstance(exp_raw, bool) or not isinstance(exp_raw, (int, float)):
        raise TokenError("invalid token payload")
    iat = int(iat_raw)
    exp = int(exp_raw)
    if exp <= iat:
        raise TokenError("invalid token payload")

    current = _as_epoch(now)
    if current >= exp:
        raise TokenError("token expired")
    if iat > current + _FUTURE_IAT_SKEW_SECONDS:
        raise TokenError("token is not yet valid")
    return TokenClaims(
        subject=subject,
        issued_at=datetime.fromtimestamp(iat, tz=UTC),
        expires_at=datetime.fromtimestamp(exp, tz=UTC),
    )
