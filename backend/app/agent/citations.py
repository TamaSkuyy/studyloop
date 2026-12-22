"""Evidence registry and final-output validation for the study agent.

The model may only cite chunk ids that the server surfaced during this run.
``validate_final_output`` checks the structured final answer against the
evidence registry and the answer-kind rules, returning a ``ValidatedFinal`` or
raising ``FinalValidationError`` with every rule violation (used verbatim in
the one allowed repair message). Everything here is pure and unit-testable.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.agent.contracts import (
    FINAL_KINDS,
    EvidenceRef,
    FinalValidationError,
    ValidatedFinal,
    answer_char_limit,
)

_UUID_MARKER_RE = re.compile(
    r"\[([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]"
)
_LEAK_MARKER_RE = re.compile(r"\[(?:E\d+|S\d+|chunk_\d+|\d+)\]")
_MAX_REPORTED_IDS = 5


class EvidenceRegistry:
    """Chunk metadata surfaced to the model during one run, keyed by chunk id."""

    def __init__(self) -> None:
        self._refs: dict[str, EvidenceRef] = {}

    def add(self, ref: EvidenceRef) -> None:
        self._refs[ref.chunk_id.lower()] = ref

    def add_many(self, refs: Iterable[EvidenceRef]) -> None:
        for ref in refs:
            self.add(ref)

    def __contains__(self, chunk_id: object) -> bool:
        return isinstance(chunk_id, str) and chunk_id.lower() in self._refs

    def __len__(self) -> int:
        return len(self._refs)

    def get(self, chunk_id: str) -> EvidenceRef | None:
        return self._refs.get(str(chunk_id).lower())

    def chunk_ids(self) -> tuple[str, ...]:
        """Registered ids in first-seen order."""

        return tuple(ref.chunk_id for ref in self._refs.values())

    def refs(self) -> list[EvidenceRef]:
        return list(self._refs.values())


def strip_code_fence(text: str) -> str:
    """Remove one surrounding markdown code fence if present."""

    stripped = text.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3:
            return "\n".join(lines[1:-1]).strip()
        return ""
    return stripped


def _format_ids(ids: Sequence[str]) -> str:
    shown = list(ids)[:_MAX_REPORTED_IDS]
    suffix = "" if len(ids) <= _MAX_REPORTED_IDS else f" (+{len(ids) - _MAX_REPORTED_IDS} more)"
    return ", ".join(shown) + suffix


def validate_final_output(
    raw: str | None,
    registry: EvidenceRegistry,
    side_effects: Sequence[Mapping[str, Any]],
    settings: Any,
) -> ValidatedFinal:
    """Validate the model's final JSON object against the run's evidence.

    ``side_effects`` holds the side-effect dicts of successful mutating tools
    in call order. Raises ``FinalValidationError`` listing every violation.
    """

    max_answer_chars = answer_char_limit(settings)
    if not isinstance(raw, str) or not raw.strip():
        raise FinalValidationError(["Final output was empty; return a JSON object."])
    text = strip_code_fence(raw)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FinalValidationError([f"Final output was not valid JSON ({exc.msg})."]) from exc
    if not isinstance(payload, dict):
        raise FinalValidationError(["Final output must be a single JSON object."])

    errors: list[str] = []
    kind = payload.get("kind")
    if kind not in FINAL_KINDS:
        errors.append("kind must be one of: " + ", ".join(FINAL_KINDS) + ".")
        kind = None

    answer = payload.get("answer")
    answer_text = ""
    if not isinstance(answer, str):
        errors.append("answer must be a string.")
    else:
        answer_text = answer.strip()
        if not answer_text:
            errors.append("answer must not be empty.")
        elif len(answer_text) > max_answer_chars:
            errors.append(f"answer is too long ({len(answer_text)} chars; max {max_answer_chars}).")

    raw_citations = payload.get("citations", [])
    citation_entries: list[str] = []
    if raw_citations is None:
        raw_citations = []
    if not isinstance(raw_citations, list):
        errors.append("citations must be a list of chunk id strings.")
    else:
        for entry in raw_citations:
            if not isinstance(entry, str) or not entry.strip():
                errors.append("citations must contain only non-empty chunk id strings.")
                continue
            citation_entries.append(entry.strip())

    # Inline markers: evidence labels like [E1] are never valid; every [uuid]
    # must resolve to a chunk that was actually surfaced in this run.
    leak_tokens = list(dict.fromkeys(_LEAK_MARKER_RE.findall(answer_text)))
    if leak_tokens:
        errors.append(
            "answer contains internal evidence labels ("
            + _format_ids(leak_tokens)
            + "); cite the exact chunk UUID in square brackets instead."
        )
    inline_ids = [value.lower() for value in _UUID_MARKER_RE.findall(answer_text)]
    inline_unique = list(dict.fromkeys(inline_ids))
    unknown_inline = [value for value in inline_unique if value not in registry]
    if unknown_inline:
        errors.append(
            "answer cites chunk id(s) that were not surfaced in this run: "
            + _format_ids(unknown_inline)
            + "."
        )

    deduped_citations = list(dict.fromkeys(entry.lower() for entry in citation_entries))
    unknown_citations = [value for value in deduped_citations if value not in registry]
    if unknown_citations:
        errors.append(
            "citations contains chunk id(s) that were not surfaced in this run: "
            + _format_ids(unknown_citations)
            + "."
        )

    effective: list[str] = []
    if kind == "grounded_answer":
        if not deduped_citations:
            errors.append("grounded_answer requires at least one valid citation.")
        if not inline_unique:
            errors.append(
                "grounded_answer requires at least one inline [chunk_id] marker in the answer."
            )
        unlisted = [value for value in inline_unique if value not in deduped_citations]
        if unlisted and deduped_citations:
            errors.append(
                "inline marker(s) are not listed in citations: " + _format_ids(unlisted) + "."
            )
        elif unlisted and not deduped_citations:
            errors.append(
                "inline marker(s) are not listed in citations: " + _format_ids(unlisted) + "."
            )
        effective = list(deduped_citations)
    elif kind == "study_action":
        if not side_effects:
            errors.append("study_action requires at least one successful write tool in this run.")
        effective = list(deduped_citations) or list(inline_unique)
    elif kind == "study_status":
        effective = list(deduped_citations) or list(inline_unique)
    elif kind == "insufficient_evidence":
        if deduped_citations or citation_entries:
            errors.append("insufficient_evidence must have an empty citations list.")
        if inline_unique:
            errors.append("insufficient_evidence must not include inline [chunk_id] markers.")
        effective = []
    else:
        effective = list(deduped_citations)

    if errors:
        raise FinalValidationError(errors)

    assert isinstance(kind, str)
    return ValidatedFinal(kind=kind, answer=answer_text, citation_ids=tuple(effective))
