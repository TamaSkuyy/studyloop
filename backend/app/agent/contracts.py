"""Shared types, constants, and pure helpers for the study agent harness.

Everything here is dependency-light and pure so the loop, tools, and tests can
share one definition of the final-output kinds, fallback copy, tool envelopes,
and the provenance normalization used by ``grade_answer``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel

try:  # The shared M2 constants live in app.constants.
    from app.constants import AGENT_MAX_TOOL_CALLS_PER_TURN as _DEFAULT_PER_TURN
    from app.constants import MAX_ANSWER_CHARS as _DEFAULT_MAX_ANSWER_CHARS
except ImportError:  # pragma: no cover - only during partial bring-up
    _DEFAULT_PER_TURN = 4
    _DEFAULT_MAX_ANSWER_CHARS = 6000

if TYPE_CHECKING:
    from psycopg import AsyncConnection

    from app.agent.citations import EvidenceRegistry
    from app.config import Settings
    from app.providers.base import Provider

FINAL_KINDS = ("grounded_answer", "study_action", "study_status", "insufficient_evidence")
RUN_STATUSES = (
    "running",
    "completed",
    "refused",
    "budget_exceeded",
    "invalid_output",
    "error",
)
MUTATING_TOOLS = frozenset({"create_quiz", "create_flashcards", "grade_answer", "write_note"})
TOOL_ERROR_CODES = frozenset(
    {
        "invalid_arguments",
        "not_found",
        "not_ready",
        "permission_denied",
        "too_large",
        "conflict",
        "internal_error",
        "budget_exceeded",
    }
)

# Canonical user-facing fallback copy, persisted as the assistant message for
# non-answer terminal states. Must stay in sync with the API/UI contract.
FALLBACK_MESSAGES: dict[str, str] = {
    "budget_exceeded": (
        "The study assistant stopped because it reached its safety limit (budget). "
        "Try a narrower request."
    ),
    "invalid_output": (
        "The study assistant couldn't produce a valid, grounded response. Please try again."
    ),
    "error": "The study assistant ran into a problem and stopped. Please try again.",
}

# Output bounds for stored trace payloads and tool results.
MAX_TOOL_ARGUMENT_CHARS = 8000
MAX_ERROR_CHARS = 500
MAX_STORED_STRING = 4000
MAX_RESULT_SUMMARY_CHARS = 2000
MAX_STEP_PAYLOAD_CHARS = 8000
SUMMARY_STRING_CHARS = 160
SUMMARY_LIST_ITEMS = 5
SNIPPET_CHARS = 240
TOOL_CHUNK_TEXT_CHARS = 1200

# Fallbacks used when a deployment's Settings predates a v2 field; the runner
# reads the setting first and otherwise uses the shared constants.
DEFAULT_MAX_TOOL_CALLS_PER_TURN = _DEFAULT_PER_TURN
DEFAULT_CONTEXT_TOKENS = 12000
DEFAULT_MAX_ANSWER_CHARS = _DEFAULT_MAX_ANSWER_CHARS


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """Metadata for one chunk surfaced to the model during this run."""

    chunk_id: str
    source_id: str
    source_title: str
    heading: str
    ordinal: int
    snippet: str


@dataclass(slots=True)
class ToolOutcome:
    """What a tool handler returns to the registry/runner."""

    result: dict[str, Any]
    evidence: list[EvidenceRef] = field(default_factory=list)
    side_effect: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ValidatedFinal:
    """A server-validated final answer from the model."""

    kind: str
    answer: str
    citation_ids: tuple[str, ...]


@dataclass(slots=True)
class ToolContext:
    """Per-run state a tool handler may use. Notebook comes from the run."""

    conn: AsyncConnection
    notebook_id: UUID
    registry: EvidenceRegistry
    provider: Provider
    settings: Settings
    run_id: UUID
    conversation_id: UUID
    learner_messages: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One model-callable tool: name, description, pydantic args, handler."""

    name: str
    description: str
    arguments_model: type[BaseModel]
    handler: Callable[[ToolContext, Any], Awaitable[ToolOutcome]]

    def parameters(self) -> dict[str, Any]:
        schema = self.arguments_model.model_json_schema()
        schema.pop("title", None)
        return schema


@dataclass(slots=True)
class ToolExecution:
    """The runner-facing result of executing (or rejecting) one tool call."""

    tool_name: str
    ok: bool
    envelope: dict[str, Any]
    summary: dict[str, Any]
    arguments: dict[str, Any]
    error_code: str | None = None
    error_message: str | None = None
    evidence: list[EvidenceRef] = field(default_factory=list)
    side_effect: dict[str, Any] | None = None
    latency_ms: int = 0


class FinalValidationError(ValueError):
    """The model's final object violated the output/citation contract."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors: tuple[str, ...] = tuple(errors) or ("Final output is invalid.",)
        super().__init__("; ".join(self.errors))


class ToolError(Exception):
    """A tool failed in a way that is safe to report back to the model."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code if code in TOOL_ERROR_CODES else "internal_error"
        self.message = message
        super().__init__(message)


def success_envelope(result: Mapping[str, Any]) -> dict[str, Any]:
    """Canonical tool message envelope for a successful tool call."""

    return {"ok": True, "result": jsonable(dict(result))}


def error_envelope(code: str, message: str) -> dict[str, Any]:
    """Canonical tool message envelope for a failed tool call."""

    safe_code = code if code in TOOL_ERROR_CODES else "internal_error"
    text = " ".join(str(message).split())[:MAX_ERROR_CHARS] or "The tool failed."
    return {"ok": False, "error": {"code": safe_code, "message": text}}


def jsonable(value: Any) -> Any:
    """Recursively convert a handler result to JSON-serializable values."""

    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(item) for item in value]
    return str(value)


def snippet_text(text: object, limit: int = SNIPPET_CHARS) -> str:
    """One-line collapsed snippet used in citation dicts and evidence refs."""

    collapsed = " ".join(str(text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


def truncate_chunk_text(text: object, limit: int = TOOL_CHUNK_TEXT_CHARS) -> str:
    """Cap staged chunk text returned to the model."""

    raw = str(text or "")
    if len(raw) <= limit:
        return raw
    return raw[:limit]


def evidence_ref_from_chunk(
    *,
    chunk_id: object,
    source_id: object,
    source_title: object,
    heading: object = "",
    ordinal: object = 0,
    text: object = "",
) -> EvidenceRef:
    """Build an ``EvidenceRef`` from a chunk row (service or search shape)."""

    try:
        ordinal_value = int(ordinal or 0)
    except (TypeError, ValueError):
        ordinal_value = 0
    return EvidenceRef(
        chunk_id=str(chunk_id),
        source_id=str(source_id),
        source_title=str(source_title or "Untitled"),
        heading=str(heading or ""),
        ordinal=ordinal_value,
        snippet=snippet_text(text),
    )


# ---------------------------------------------------------------------------
# Provenance normalization (grade_answer)
# ---------------------------------------------------------------------------

_WHITESPACE_RE = re.compile(r"\s+")
_QUOTE_PAIRS: dict[str, str] = {
    '"': '"',
    "'": "'",
    "“": "”",
    "‘": "’",
    "`": "`",
}


def _strip_surrounding_quotes(text: str) -> str:
    cleaned = text.strip()
    while len(cleaned) >= 2:
        opener = cleaned[0]
        closer = _QUOTE_PAIRS.get(opener)
        if closer is None or cleaned[-1] != closer:
            break
        cleaned = cleaned[1:-1].strip()
    return cleaned


def normalize_text(value: str) -> str:
    """Normalize text for provenance: NFKC, casefold, collapse ws, strip quotes."""

    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip()
    return _strip_surrounding_quotes(normalized)


def answer_is_proven(answer: str, learner_messages: Sequence[str]) -> bool:
    """Return True when the normalized answer appears in a learner message.

    The provenance invariant for ``grade_answer``: a model may only grade an
    answer the learner actually wrote in a user message of the current
    conversation context (never a synthetic note, tool output, or source text).
    """

    raw = answer.strip()
    if len(raw) >= 2 and raw[0] in _QUOTE_PAIRS and raw[-1] == _QUOTE_PAIRS[raw[0]]:
        # Preserve the pair when the learner wrote the quoted form too, but the
        # normalized forms below handle either style.
        raw = raw[1:-1].strip()
    needle = normalize_text(raw)
    if not needle:
        return False
    for message in learner_messages:
        if needle in normalize_text(message):
            return True
    return False


# ---------------------------------------------------------------------------
# Settings accessors (tolerant of v2 vs intermediate field names)
# ---------------------------------------------------------------------------


def answer_char_limit(settings: Any) -> int:
    value = getattr(settings, "agent_max_answer_chars", None)
    if value is None:
        value = getattr(settings, "MAX_ANSWER_CHARS", None)
    try:
        parsed = int(value) if value is not None else DEFAULT_MAX_ANSWER_CHARS
    except (TypeError, ValueError):
        parsed = DEFAULT_MAX_ANSWER_CHARS
    return parsed if parsed > 0 else DEFAULT_MAX_ANSWER_CHARS


def per_turn_tool_limit(settings: Any) -> int:
    value = getattr(settings, "agent_max_tool_calls_per_turn", None)
    if value is None:
        value = getattr(settings, "AGENT_MAX_TOOL_CALLS_PER_TURN", None)
    try:
        parsed = int(value) if value is not None else DEFAULT_MAX_TOOL_CALLS_PER_TURN
    except (TypeError, ValueError):
        parsed = DEFAULT_MAX_TOOL_CALLS_PER_TURN
    return parsed if parsed > 0 else DEFAULT_MAX_TOOL_CALLS_PER_TURN


def context_token_budget(settings: Any) -> int:
    value = getattr(settings, "agent_context_tokens", None)
    try:
        parsed = int(value) if value is not None else DEFAULT_CONTEXT_TOKENS
    except (TypeError, ValueError):
        parsed = DEFAULT_CONTEXT_TOKENS
    return parsed if parsed > 0 else DEFAULT_CONTEXT_TOKENS


def usage_tokens(usage: Mapping[str, Any] | None) -> tuple[int, int]:
    """Extract (input, output) token counts from either provider naming style."""

    if not usage:
        return 0, 0
    raw_input = usage.get("input_tokens", usage.get("prompt_tokens", 0))
    raw_output = usage.get("output_tokens", usage.get("completion_tokens", 0))
    try:
        input_tokens = max(0, int(raw_input or 0))
    except (TypeError, ValueError):
        input_tokens = 0
    try:
        output_tokens = max(0, int(raw_output or 0))
    except (TypeError, ValueError):
        output_tokens = 0
    return input_tokens, output_tokens


def safe_error_message(exc: BaseException) -> str:
    """A bounded, single-line error message safe to store or return."""

    text = " ".join(str(exc).split())
    if not text:
        return exc.__class__.__name__
    return text[:MAX_ERROR_CHARS]
