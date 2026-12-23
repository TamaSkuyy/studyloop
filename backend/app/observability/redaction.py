"""Redaction helpers for logs and stored error messages.

Configured secrets (provider keys, the demo access code, the session signing
secret, and explicit redaction terms) plus key-shaped strings and database
DSNs are removed before anything is logged or stored.
"""

from __future__ import annotations

import re

from app.config import Settings, secret_value

REDACTED = "[redacted]"
MAX_ERROR_CHARS = 500

_SECRET_ATTRS = ("llm_api_key", "embedding_api_key", "demo_access_code", "session_secret")
_KEY_PATTERN_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b")
_DSN_PATTERN_RE = re.compile(r"(?i)\b(postgres(?:ql)?://)[^\s'\"<>]+")


def _configured_secrets(settings: Settings) -> list[str]:
    values: list[str] = []
    for name in _SECRET_ATTRS:
        raw = getattr(settings, name, None)
        if raw is None:
            continue
        if hasattr(raw, "get_secret_value"):
            text = secret_value(raw)
        else:
            text = str(raw).strip() or None
        if text and text not in values:
            values.append(text)
    terms = getattr(settings, "secret_redaction_terms", "") or ""
    for term in str(terms).split(","):
        cleaned = term.strip()
        if len(cleaned) >= 4 and cleaned not in values:
            values.append(cleaned)
    # Longest first so a secret that contains a shorter one is redacted whole.
    values.sort(key=len, reverse=True)
    return values


def sanitize_text(text: str, settings: Settings, *, limit: int = MAX_ERROR_CHARS) -> str:
    """Redact secrets, collapse whitespace, and bound one log/stored string."""
    cleaned = text or ""
    for secret in _configured_secrets(settings):
        if secret in cleaned:
            cleaned = cleaned.replace(secret, REDACTED)
    cleaned = _KEY_PATTERN_RE.sub(REDACTED, cleaned)
    cleaned = _DSN_PATTERN_RE.sub(rf"\1{REDACTED}", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1] + "…"
    return cleaned


def sanitize_exception(
    exc: BaseException, settings: Settings, *, limit: int = MAX_ERROR_CHARS
) -> str:
    """A bounded, single-line, secret-free message for an exception."""
    text = sanitize_text(str(exc), settings, limit=limit)
    if not text:
        return type(exc).__name__
    return text
