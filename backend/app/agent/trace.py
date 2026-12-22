"""Trace persistence, secret redaction, and trace read helpers for the agent.

Every model turn, tool call, validation, and final outcome is recorded under one
``agent_run`` so the learner can inspect what happened. Configured provider
secrets (plus the deployment's configured redaction terms and common
key-shaped strings) are redacted before any payload is written, and stored
payloads are bounded in size.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.config import Settings, secret_value
from app.errors import NotFoundError
from app.serializers import iso
from app.services.notebooks import as_uuid, ensure_notebook

REDACTED = "[redacted]"
TRUNCATION_SUFFIX = "…[truncated]"
MAX_STORED_STRING = 4000
MAX_RESULT_SUMMARY_CHARS = 2000
MAX_PAYLOAD_CHARS = 8000
SUMMARY_STRING_CHARS = 160
SUMMARY_LIST_ITEMS = 5
_PREVIEW_CHARS = 120

_KEY_PATTERN_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b")
_SECRET_ATTRS = ("llm_api_key", "embedding_api_key")
# Keys whose content is bulky evidence text or a duplicated snippet: the trace
# keeps ids/counts and drops the payload so result summaries stay compact.
_VOLATILE_KEYS = frozenset({"text", "snippet"})

_RUN_COLUMNS = """
id, notebook_id, conversation_id, status, result_kind, model, prompt_version,
started_at, finished_at, step_count, tool_call_count, input_tokens,
output_tokens, latency_ms, error_code, error_message
"""


def _configured_secrets(settings: Any) -> list[str]:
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
    # Deployment-configured synthetic test/redaction terms (comma-separated).
    terms = getattr(settings, "secret_redaction_terms", None)
    raw_terms: list[str] = []
    if isinstance(terms, str):
        raw_terms = terms.split(",")
    elif isinstance(terms, (list, tuple, set, frozenset)):
        raw_terms = [str(item) for item in terms]
    for term in raw_terms:
        cleaned = term.strip()
        if len(cleaned) >= 4 and cleaned not in values:
            values.append(cleaned)
    # Longest first so a secret that contains another is redacted as a whole.
    values.sort(key=len, reverse=True)
    return values


def _redact_value(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, str):
        cleaned = value
        for secret in secrets:
            if secret in cleaned:
                cleaned = cleaned.replace(secret, REDACTED)
        return _KEY_PATTERN_RE.sub(REDACTED, cleaned)
    if isinstance(value, Mapping):
        return {
            (_redact_value(key, secrets) if isinstance(key, str) else key): _redact_value(
                item, secrets
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_value(item, secrets) for item in value]
    return value


def redact(value: Any, settings: Any) -> Any:
    """Recursively replace configured secret values (and key-shaped tokens)."""

    return _redact_value(value, _configured_secrets(settings))


def truncate_text(text: str, limit: int = MAX_STORED_STRING) -> str:
    """Bound one stored string; long values keep a visible truncation marker."""

    if limit <= 0 or len(text) <= limit:
        return text
    return text[:limit] + TRUNCATION_SUFFIX


def _json_safe(value: Any, string_limit: int) -> Any:
    if isinstance(value, str):
        return truncate_text(value, string_limit)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item, string_limit) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item, string_limit) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return truncate_text(str(value), string_limit)


def bound_json(
    value: Any,
    settings: Any,
    *,
    max_chars: int,
    string_limit: int = MAX_STORED_STRING,
) -> dict[str, Any]:
    """Redact and bound a payload so it is safe to store in a JSONB trace column.

    Always returns a dict: long strings are truncated, and if the serialized
    form still exceeds ``max_chars`` it is replaced by a truncated preview.
    """

    redacted = redact(value, settings)
    if not isinstance(redacted, Mapping):
        redacted = {"value": redacted}
    safe = _json_safe(dict(redacted), string_limit)
    try:
        serialized = json.dumps(safe, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        serialized = json.dumps({"value": str(safe)}, ensure_ascii=False)
    if len(serialized) <= max_chars:
        return safe
    keep = max(64, max_chars - 64)
    return {"truncated": True, "preview": serialized[:keep]}


# ---------------------------------------------------------------------------
# Tool result summaries (bounded, no evidence text)
# ---------------------------------------------------------------------------


def _summary_scalar(value: Any, max_string: int) -> Any:
    if isinstance(value, str):
        return truncate_text(value, max_string)
    if isinstance(value, Mapping):
        return {
            str(key): _summary_scalar(item, max_string)
            for key, item in value.items()
            if str(key) not in _VOLATILE_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_summary_scalar(item, max_string) for item in list(value)[:SUMMARY_LIST_ITEMS]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return truncate_text(str(value), max_string)


def summarize_tool_result(
    result: Any,
    *,
    has_more: bool = False,
    max_string: int = SUMMARY_STRING_CHARS,
    max_items: int = SUMMARY_LIST_ITEMS,
) -> dict[str, Any]:
    """Build the compact ``tool_calls.result_summary`` for one tool result.

    Keeps status/count/ids and short strings, drops chunk ``text``/``snippet``
    strings, truncates other strings to ``max_string`` (with an ellipsis),
    shortens result lists to ``max_items``, and adds ``truncated: true`` when
    more items existed than were kept.
    """

    truncated = bool(has_more)
    if isinstance(result, Mapping):
        built: dict[str, Any] = {}
        for key, value in result.items():
            name = str(key)
            if name in _VOLATILE_KEYS:
                continue
            if isinstance(value, str):
                built[name] = truncate_text(value, max_string)
            elif isinstance(value, Mapping):
                built[name] = {
                    str(inner_key): _summary_scalar(inner_item, max_string)
                    for inner_key, inner_item in value.items()
                    if str(inner_key) not in _VOLATILE_KEYS
                }
            elif isinstance(value, (list, tuple)):
                items = list(value)
                if len(items) > max_items:
                    truncated = True
                built[name] = [_summary_scalar(item, max_string) for item in items[:max_items]]
            else:
                built[name] = _summary_scalar(value, max_string)
        summary: dict[str, Any] = built
    elif isinstance(result, (list, tuple)):
        items = list(result)
        if len(items) > max_items:
            truncated = True
        summary = {"items": [_summary_scalar(item, max_string) for item in items[:max_items]]}
    elif isinstance(result, str):
        summary = {"value": truncate_text(result, max_string)}
    else:
        summary = {"value": result}
    if truncated:
        summary = {"truncated": True, **summary}
    return summary


# ---------------------------------------------------------------------------
# Trace persistence
# ---------------------------------------------------------------------------


class TraceStore:
    """Writes ``agent_steps`` and ``tool_calls`` rows for one run."""

    def __init__(self, conn: AsyncConnection, run_id: str | UUID, settings: Any) -> None:
        self._conn = conn
        self._run_id = as_uuid(run_id)
        self._settings = settings
        self._next_step_index = 0

    @property
    def run_id(self) -> UUID:
        return self._run_id

    def allocate_step(self) -> int:
        """Return the next sequential event index (0, 1, 2, ...)."""

        index = self._next_step_index
        self._next_step_index += 1
        return index

    def event_count(self) -> int:
        return self._next_step_index

    async def record_step(
        self,
        *,
        kind: str,
        payload: Mapping[str, Any] | None = None,
        step_index: int | None = None,
        tool_call_id: str | UUID | None = None,
        latency_ms: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> str:
        index = self.allocate_step() if step_index is None else int(step_index)
        if index >= self._next_step_index:
            self._next_step_index = index + 1
        bounded = bound_json(payload or {}, self._settings, max_chars=MAX_PAYLOAD_CHARS)
        cursor = await self._conn.execute(
            """
            INSERT INTO agent_steps (
                run_id, step_index, kind, tool_call_id, latency_ms,
                input_tokens, output_tokens, payload
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                self._run_id,
                index,
                kind,
                as_uuid(tool_call_id) if tool_call_id is not None else None,
                max(0, int(latency_ms)),
                max(0, int(input_tokens)),
                max(0, int(output_tokens)),
                Jsonb(bounded),
            ),
        )
        row = await cursor.fetchone()
        assert row is not None
        return str(row["id"])

    async def record_tool_call(
        self,
        *,
        step_index: int,
        tool_name: str,
        arguments: Any,
        status: str,
        result_summary: Any,
        error_code: str | None = None,
        side_effect: Mapping[str, Any] | None = None,
        latency_ms: int = 0,
    ) -> str:
        bounded_args = bound_json(arguments or {}, self._settings, max_chars=MAX_PAYLOAD_CHARS)
        bounded_result = bound_json(
            result_summary or {}, self._settings, max_chars=MAX_RESULT_SUMMARY_CHARS
        )
        bounded_effect = (
            bound_json(side_effect, self._settings, max_chars=MAX_RESULT_SUMMARY_CHARS)
            if side_effect
            else {}
        )
        cursor = await self._conn.execute(
            """
            INSERT INTO tool_calls (
                run_id, step_index, tool_name, arguments, status,
                result_summary, error_code, side_effect, latency_ms
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                self._run_id,
                int(step_index),
                tool_name[:200],
                Jsonb(bounded_args),
                status if status in ("ok", "error") else "error",
                Jsonb(bounded_result),
                error_code,
                Jsonb(bounded_effect),
                max(0, int(latency_ms)),
            ),
        )
        row = await cursor.fetchone()
        assert row is not None
        return str(row["id"])


# ---------------------------------------------------------------------------
# Trace read model
# ---------------------------------------------------------------------------


def _price_value(settings: Any, *names: str) -> float | None:
    for name in names:
        raw = getattr(settings, name, None)
        if raw is not None:
            try:
                return float(raw)
            except (TypeError, ValueError):
                return None
    return None


def _local_cost_usd(usage: Mapping[str, int], settings: Any) -> float | None:
    input_price = _price_value(settings, "price_input_usd_per_1m", "llm_input_price_per_million")
    output_price = _price_value(settings, "price_output_usd_per_1m", "llm_output_price_per_million")
    if input_price is None and output_price is None:
        return None
    in_price = input_price or 0.0
    out_price = output_price or 0.0
    if in_price == 0.0 and out_price == 0.0:
        return None
    cost = (
        int(usage.get("input_tokens") or 0) * in_price
        + int(usage.get("output_tokens") or 0) * out_price
    ) / 1_000_000
    return round(cost, 6)


def estimate_run_cost(input_tokens: int, output_tokens: int, settings: Any) -> float | None:
    """Cost estimate for a run; uses ``study.estimate_cost_usd`` when exposed."""

    usage = {
        "input_tokens": max(0, int(input_tokens or 0)),
        "output_tokens": max(0, int(output_tokens or 0)),
    }
    if usage["input_tokens"] <= 0 and usage["output_tokens"] <= 0:
        return None
    try:
        from app.services import study as study_service
    except Exception:  # pragma: no cover - only during partial bring-up
        study_service = None  # type: ignore[assignment]
    estimator = getattr(study_service, "estimate_cost_usd", None)
    if callable(estimator):
        try:
            cost = estimator(usage, settings)
        except Exception:
            cost = None
        if cost is not None:
            return round(float(cost), 6)
    return _local_cost_usd(usage, settings)


def run_summary(row: Mapping[str, Any], settings: Any) -> dict[str, Any]:
    """Serialize one ``agent_runs`` row for API responses and run lists."""

    input_tokens = int(row.get("input_tokens") or 0)
    output_tokens = int(row.get("output_tokens") or 0)
    return {
        "id": str(row["id"]),
        "notebook_id": str(row["notebook_id"]),
        "conversation_id": str(row["conversation_id"]),
        "status": row["status"],
        "result_kind": row.get("result_kind"),
        "model": row.get("model") or "",
        "prompt_version": row.get("prompt_version") or "",
        "started_at": iso(row.get("started_at")),
        "finished_at": iso(row.get("finished_at")),
        "step_count": int(row.get("step_count") or 0),
        "tool_call_count": int(row.get("tool_call_count") or 0),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "latency_ms": int(row.get("latency_ms") or 0),
        "cost_usd": estimate_run_cost(input_tokens, output_tokens, settings),
        "error_code": row.get("error_code"),
    }


async def list_runs(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    settings: Settings,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Return recent run summaries for one notebook, newest first."""

    notebook_uuid = await ensure_notebook(conn, notebook_id)
    try:
        bound = int(limit)
    except (TypeError, ValueError):
        bound = 20
    bound = max(1, min(bound, 50))
    cursor = await conn.execute(
        f"""
        SELECT {_RUN_COLUMNS}
        FROM agent_runs
        WHERE notebook_id = %s
        ORDER BY started_at DESC, created_at DESC, id DESC
        LIMIT %s
        """,
        (notebook_uuid, bound),
    )
    return [run_summary(row, settings) for row in await cursor.fetchall()]


async def get_run(
    conn: AsyncConnection,
    notebook_id: str | UUID,
    run_id: str | UUID,
    settings: Settings,
) -> dict[str, Any]:
    """Return one run summary plus ``error_message``, ordered steps, tool calls."""

    notebook_uuid = await ensure_notebook(conn, notebook_id)
    try:
        run_uuid = as_uuid(run_id)
    except (TypeError, ValueError, AttributeError):
        raise NotFoundError("Run not found.") from None
    cursor = await conn.execute(
        f"""
        SELECT {_RUN_COLUMNS}
        FROM agent_runs
        WHERE id = %s AND notebook_id = %s
        """,
        (run_uuid, notebook_uuid),
    )
    row = await cursor.fetchone()
    if row is None:
        raise NotFoundError("Run not found.")
    summary = run_summary(row, settings)
    raw_error = row.get("error_message")
    error_message = redact(raw_error, settings) if raw_error else None

    cursor = await conn.execute(
        """
        SELECT id, step_index, kind, tool_call_id, latency_ms,
               input_tokens, output_tokens, payload, created_at
        FROM agent_steps
        WHERE run_id = %s
        ORDER BY step_index ASC, id ASC
        """,
        (run_uuid,),
    )
    steps: list[dict[str, Any]] = []
    for step in await cursor.fetchall():
        payload = redact(step.get("payload"), settings)
        steps.append(
            {
                "id": str(step["id"]),
                "step_index": int(step["step_index"]),
                "kind": step["kind"],
                "tool_call_id": str(step["tool_call_id"]) if step.get("tool_call_id") else None,
                "latency_ms": int(step.get("latency_ms") or 0),
                "input_tokens": int(step.get("input_tokens") or 0),
                "output_tokens": int(step.get("output_tokens") or 0),
                "payload": payload if isinstance(payload, dict) else {},
                "created_at": iso(step.get("created_at")),
            }
        )

    cursor = await conn.execute(
        """
        SELECT id, step_index, tool_name, arguments, status, result_summary,
               error_code, side_effect, latency_ms, created_at
        FROM tool_calls
        WHERE run_id = %s
        ORDER BY step_index ASC, created_at ASC, id ASC
        """,
        (run_uuid,),
    )
    tool_calls: list[dict[str, Any]] = []
    for call in await cursor.fetchall():
        arguments = redact(call.get("arguments"), settings)
        result_summary = redact(call.get("result_summary"), settings)
        side_effect = redact(call.get("side_effect"), settings)
        tool_calls.append(
            {
                "id": str(call["id"]),
                "step_index": int(call["step_index"]),
                "tool_name": call["tool_name"],
                "arguments": arguments if isinstance(arguments, dict) else {},
                "status": call["status"],
                "result_summary": result_summary if isinstance(result_summary, dict) else {},
                "error_code": call.get("error_code"),
                "side_effect": side_effect if isinstance(side_effect, dict) else {},
                "latency_ms": int(call.get("latency_ms") or 0),
                "created_at": iso(call.get("created_at")),
            }
        )
    return {
        **summary,
        "error_message": error_message,
        "steps": steps,
        "tool_calls": tool_calls,
    }
