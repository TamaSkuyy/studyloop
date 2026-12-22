"""Parse and validate the model's grounded-answer JSON output."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.constants import REFUSAL_MESSAGE

_MARKER_RE = re.compile(r"\[(E\d+)\]")


class InvalidModelOutput(ValueError):
    """The provider response was not the required JSON object."""


class InvalidCitations(ValueError):
    """The answer cited no evidence or cited evidence that was not provided."""


@dataclass(frozen=True, slots=True)
class ParsedAnswer:
    answer: str
    insufficient_evidence: bool
    evidence_ids: tuple[str, ...]


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3:
            return "\n".join(lines[1:-1]).strip()
        return ""
    return stripped


def parse_model_output(raw: str) -> tuple[str, bool]:
    """Return (answer, insufficient_evidence) or raise InvalidModelOutput."""
    text = _strip_code_fence(raw)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidModelOutput("Model output was not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise InvalidModelOutput("Model output was not a JSON object.")
    if "answer" not in payload or "insufficient_evidence" not in payload:
        raise InvalidModelOutput("Model output is missing required fields.")
    answer = payload["answer"]
    insufficient = payload["insufficient_evidence"]
    if not isinstance(answer, str):
        raise InvalidModelOutput("Model answer must be a string.")
    if not isinstance(insufficient, bool):
        raise InvalidModelOutput("insufficient_evidence must be a boolean.")
    return answer.strip(), insufficient


def validate_citations(raw: str, valid_evidence_ids: Sequence[str]) -> ParsedAnswer:
    """Validate a raw model response against the provided evidence ids.

    A refusal is normalised to the server's fixed refusal text with no
    citations. A grounded answer must carry at least one [E#] marker and every
    marker must refer to an id that was actually provided to the model.
    """
    answer, insufficient = parse_model_output(raw)
    if insufficient:
        return ParsedAnswer(
            answer=REFUSAL_MESSAGE,
            insufficient_evidence=True,
            evidence_ids=(),
        )
    if not answer:
        raise InvalidModelOutput("Model output was neither an answer nor a refusal.")
    markers = _MARKER_RE.findall(answer)
    if not markers:
        raise InvalidCitations("Model answer included no evidence citations.")
    valid = set(valid_evidence_ids)
    unknown = sorted({marker for marker in markers if marker not in valid})
    if unknown:
        raise InvalidCitations("Model answer cited evidence that was not provided.")
    ordered = tuple(dict.fromkeys(markers))
    return ParsedAnswer(answer=answer, insufficient_evidence=False, evidence_ids=ordered)
