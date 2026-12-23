"""Stdlib logging configured to emit one JSON object per line on stdout.

Two event shapes are part of the M3 contract:

- ``http_request``: one line per ``/api/*`` request (health checks excluded).
- ``app_error``: one line per 5xx error.

``LOG_JSON=false`` switches to a plain-text line format for local reading.
Request bodies, query text, tokens, access codes, API keys, and provider
prompts are never logged.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from app.config import Settings

_LOGGER_NAME = "studyloop"
_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "warn": logging.WARNING,
    "error": logging.ERROR,
}
_STANDARD_RECORD_ATTRS = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "message",
        "taskName",
    }
)


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()


class _StdoutHandler(logging.Handler):
    """Write formatted lines to the *current* ``sys.stdout``.

    Resolving stdout at emit time keeps logs capturable by test harnesses that
    replace ``sys.stdout`` after the app is created.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            sys.stdout.write(self.format(record) + "\n")
            sys.stdout.flush()
        except Exception:  # pragma: no cover - logging must never crash the app
            self.handleError(record)


class JsonLogFormatter(logging.Formatter):
    """Serialize one log record as a single JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        event = getattr(record, "_event", None)
        fields = getattr(record, "_fields", None)
        payload: dict[str, Any] = {"ts": _timestamp(), "level": record.levelname.lower()}
        if event is None:
            payload["event"] = "log"
            payload["message"] = record.getMessage()
        else:
            payload["event"] = event
        if isinstance(fields, dict):
            payload.update(fields)
        return json.dumps(payload, separators=(",", ":"), default=str, ensure_ascii=False)


class TextLogFormatter(logging.Formatter):
    """Human-readable line format used when ``LOG_JSON=false``."""

    def format(self, record: logging.LogRecord) -> str:
        event = getattr(record, "_event", None) or "log"
        fields = getattr(record, "_fields", None)
        parts = [_timestamp(), record.levelname.lower(), str(event)]
        if isinstance(fields, dict):
            for key, value in fields.items():
                rendered = value
                if isinstance(value, (dict, list, tuple)):
                    rendered = json.dumps(value, default=str, ensure_ascii=False)
                parts.append(f"{key}={rendered}")
        if event == "log":
            parts.append(record.getMessage())
        return " ".join(parts)


def configure_logging(settings: Settings) -> None:
    """Attach exactly one stdout handler to the ``studyloop`` logger."""
    level = _LEVELS.get(str(settings.log_level or "INFO").strip().lower(), logging.INFO)
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(level)
    for handler in list(logger.handlers):
        if getattr(handler, "_studyloop_handler", False):
            logger.removeHandler(handler)
    handler = _StdoutHandler()
    handler._studyloop_handler = True  # type: ignore[attr-defined]
    handler.setFormatter(JsonLogFormatter() if settings.log_json else TextLogFormatter())
    logger.addHandler(handler)


def log_event(event: str, *, level: str = "info", **fields: Any) -> None:
    """Emit one structured log event on the ``studyloop`` logger."""
    logger = logging.getLogger(_LOGGER_NAME)
    logger.log(
        _LEVELS.get(str(level).lower(), logging.INFO),
        event,
        extra={"_event": event, "_fields": fields},
    )


def log_fields(record: logging.LogRecord) -> dict[str, Any]:
    """Return the structured fields attached to a record (for tests/adapters)."""
    fields = getattr(record, "_fields", None)
    if isinstance(fields, dict):
        return dict(fields)
    return {
        key: value for key, value in record.__dict__.items() if key not in _STANDARD_RECORD_ATTRS
    }
