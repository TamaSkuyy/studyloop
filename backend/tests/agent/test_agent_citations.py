"""Pure unit tests for the evidence registry and final-output validation."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.agent.citations import (
    EvidenceRegistry,
    strip_code_fence,
    validate_final_output,
)
from app.agent.contracts import EvidenceRef, FinalValidationError

CID = "11111111-1111-4111-8111-111111111111"
CID2 = "22222222-2222-4222-8222-222222222222"
UNKNOWN = "33333333-3333-4333-8333-333333333333"


def _ref(chunk_id: str) -> EvidenceRef:
    return EvidenceRef(
        chunk_id=chunk_id,
        source_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        source_title="Biology notes",
        heading="Photosynthesis",
        ordinal=0,
        snippet="Plants use chlorophyll.",
    )


def _registry() -> EvidenceRegistry:
    registry = EvidenceRegistry()
    registry.add_many([_ref(CID), _ref(CID2)])
    return registry


def _settings(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {"agent_max_answer_chars": 6000}
    values.update(overrides)
    return SimpleNamespace(**values)


def _validate(
    payload: object,
    *,
    side_effects: list[dict[str, Any]] | None = None,
    settings: SimpleNamespace | None = None,
    registry: EvidenceRegistry | None = None,
):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    return validate_final_output(
        raw,
        registry or _registry(),
        side_effects or [],
        settings or _settings(),
    )


def _errors(payload: object, **kwargs: Any) -> str:
    with pytest.raises(FinalValidationError) as captured:
        _validate(payload, **kwargs)
    return "; ".join(captured.value.errors)


# ---------------------------------------------------------------------------
# Registry + fence helpers
# ---------------------------------------------------------------------------


def test_evidence_registry_is_case_insensitive_and_ordered() -> None:
    registry = EvidenceRegistry()
    registry.add(_ref(CID))
    registry.add(_ref(CID.upper()))
    registry.add(_ref(CID2))
    assert len(registry) == 2
    assert CID in registry
    assert CID.upper() in registry
    assert UNKNOWN not in registry
    assert "not-a-uuid" not in registry
    assert registry.get(CID.upper()) is not None
    assert registry.get(UNKNOWN) is None
    assert registry.chunk_ids() == (CID, CID2)
    assert [ref.chunk_id for ref in registry.refs()] == [CID, CID2]


def test_strip_code_fence_removes_one_surrounding_fence() -> None:
    assert strip_code_fence('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_code_fence('  {"a": 1}  ') == '{"a": 1}'
    assert strip_code_fence("```json\n```") == ""


# ---------------------------------------------------------------------------
# grounded_answer
# ---------------------------------------------------------------------------


def test_grounded_answer_accepts_inline_marker_and_citation() -> None:
    result = _validate(
        {
            "kind": "grounded_answer",
            "answer": f"Plants use chlorophyll to make food [{CID}].",
            "citations": [CID],
        }
    )
    assert result.kind == "grounded_answer"
    assert result.citation_ids == (CID,)
    assert result.answer.startswith("Plants use chlorophyll")


def test_grounded_answer_accepts_fenced_json() -> None:
    raw = (
        "```json\n"
        + json.dumps(
            {
                "kind": "grounded_answer",
                "answer": f"Chlorophyll absorbs light [{CID}].",
                "citations": [CID],
            }
        )
        + "\n```"
    )
    result = _validate(raw)
    assert result.kind == "grounded_answer"
    assert result.citation_ids == (CID,)


def test_grounded_answer_dedupes_and_lowercases_citation_ids() -> None:
    result = _validate(
        {
            "kind": "grounded_answer",
            "answer": f"Chlorophyll [{CID.upper()}] and water [{CID2}].",
            "citations": [CID.upper(), CID2, CID],
        }
    )
    assert result.citation_ids == (CID, CID2)


def test_grounded_answer_requires_citations() -> None:
    message = _errors(
        {"kind": "grounded_answer", "answer": f"Chlorophyll [{CID}].", "citations": []}
    )
    assert "grounded_answer requires at least one valid citation." in message
    assert "inline marker(s) are not listed in citations" in message


def test_grounded_answer_requires_inline_marker() -> None:
    message = _errors({"kind": "grounded_answer", "answer": "Chlorophyll.", "citations": [CID]})
    assert "requires at least one inline [chunk_id] marker" in message


def test_grounded_answer_rejects_unlisted_inline_marker() -> None:
    message = _errors(
        {
            "kind": "grounded_answer",
            "answer": f"Chlorophyll [{CID}] and water [{CID2}].",
            "citations": [CID],
        }
    )
    assert "inline marker(s) are not listed in citations" in message
    assert CID2 in message


def test_grounded_answer_rejects_unsurfaced_ids() -> None:
    message = _errors(
        {
            "kind": "grounded_answer",
            "answer": f"Chlorophyll [{UNKNOWN}].",
            "citations": [UNKNOWN],
        }
    )
    assert "answer cites chunk id(s) that were not surfaced in this run" in message
    assert "citations contains chunk id(s) that were not surfaced in this run" in message
    assert UNKNOWN in message


def test_answer_rejects_internal_evidence_labels() -> None:
    message = _errors(
        {
            "kind": "grounded_answer",
            "answer": f"Chlorophyll [E1] and [chunk_2] and [7] and [S3] [{CID}].",
            "citations": [CID],
        }
    )
    assert "internal evidence labels" in message
    assert "E1" in message and "chunk_2" in message


# ---------------------------------------------------------------------------
# insufficient_evidence / study_action / study_status
# ---------------------------------------------------------------------------


def test_insufficient_evidence_accepts_empty_citations() -> None:
    result = _validate(
        {
            "kind": "insufficient_evidence",
            "answer": "The notebook does not cover that.",
            "citations": [],
        }
    )
    assert result.kind == "insufficient_evidence"
    assert result.citation_ids == ()
    assert result.answer == "The notebook does not cover that."


def test_insufficient_evidence_treats_missing_citations_as_empty() -> None:
    result = _validate({"kind": "insufficient_evidence", "answer": "Not covered."})
    assert result.citation_ids == ()


def test_insufficient_evidence_rejects_citations_and_inline_markers() -> None:
    with_citation = _errors(
        {"kind": "insufficient_evidence", "answer": "Not covered.", "citations": [CID]}
    )
    assert "insufficient_evidence must have an empty citations list" in with_citation
    with_inline = _errors(
        {"kind": "insufficient_evidence", "answer": f"Not covered [{CID}].", "citations": []}
    )
    assert "insufficient_evidence must not include inline [chunk_id] markers" in with_inline


def test_study_action_requires_a_successful_write_tool() -> None:
    message = _errors({"kind": "study_action", "answer": "Created a quiz."})
    assert "study_action requires at least one successful write tool" in message


def test_study_action_accepts_side_effect_and_infers_inline_citations() -> None:
    result = _validate(
        {"kind": "study_action", "answer": f"Created a quiz [{CID}]."},
        side_effects=[{"quiz_id": "q-1"}],
    )
    assert result.kind == "study_action"
    assert result.citation_ids == (CID,)


def test_study_action_prefers_explicit_citations() -> None:
    result = _validate(
        {
            "kind": "study_action",
            "answer": f"Created a quiz [{CID}].",
            "citations": [CID2],
        },
        side_effects=[{"quiz_id": "q-1"}],
    )
    assert result.citation_ids == (CID2,)


def test_study_action_validates_explicit_citations() -> None:
    message = _errors(
        {"kind": "study_action", "answer": "Created a quiz.", "citations": [UNKNOWN]},
        side_effects=[{"quiz_id": "q-1"}],
    )
    assert "citations contains chunk id(s) that were not surfaced in this run" in message


def test_study_status_citations_are_optional_and_validated() -> None:
    bare = _validate({"kind": "study_status", "answer": "2 of 5 cards are due."})
    assert bare.kind == "study_status"
    assert bare.citation_ids == ()
    cited = _validate(
        {
            "kind": "study_status",
            "answer": f"2 of 5 cards are due [{CID}].",
            "citations": [CID],
        }
    )
    assert cited.citation_ids == (CID,)
    with_unknown = _errors(
        {"kind": "study_status", "answer": f"Due [{UNKNOWN}].", "citations": [UNKNOWN]}
    )
    assert "not surfaced in this run" in with_unknown


# ---------------------------------------------------------------------------
# Structural validation
# ---------------------------------------------------------------------------


def test_empty_or_non_json_output_is_rejected() -> None:
    for raw in (None, "", "   "):
        with pytest.raises(FinalValidationError) as captured:
            validate_final_output(raw, _registry(), [], _settings())
        assert "empty" in str(captured.value)
    assert "not valid JSON" in _errors("{not json")
    assert "single JSON object" in _errors([1, 2, 3])


def test_bad_kind_and_answer_are_rejected() -> None:
    message = _errors({"kind": "freeform", "answer": "hi"})
    assert "kind must be one of" in message
    message = _errors({"kind": "study_status", "answer": "   "})
    assert "answer must not be empty" in message
    message = _errors({"kind": "study_status", "answer": 42})
    assert "answer must be a string" in message
    message = _errors({"kind": "study_status"})
    assert "answer must be a string" in message


def test_answer_length_limit_is_enforced() -> None:
    message = _errors(
        {"kind": "study_status", "answer": "x" * 11},
        settings=_settings(agent_max_answer_chars=10),
    )
    assert "answer is too long" in message
    assert "max 10" in message


def test_citations_must_be_a_list_of_strings() -> None:
    message = _errors({"kind": "study_status", "answer": "Due soon.", "citations": "not-a-list"})
    assert "citations must be a list of chunk id strings" in message
    message = _errors({"kind": "study_status", "answer": "Due soon.", "citations": [CID, ""]})
    assert "citations must contain only non-empty chunk id strings" in message


def test_multiple_violations_are_collected_together() -> None:
    message = _errors({"kind": "freeform", "answer": "", "citations": 7})
    assert "kind must be one of" in message
    assert "answer must not be empty" in message
    assert "citations must be a list of chunk id strings" in message
