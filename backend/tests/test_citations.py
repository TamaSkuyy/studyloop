import pytest

from app.constants import REFUSAL_MESSAGE
from app.rag.citations import (
    InvalidCitations,
    InvalidModelOutput,
    parse_model_output,
    validate_citations,
)


def test_parse_model_output_accepts_json_and_fenced_json() -> None:
    raw = '{"answer": " Hi [E1]. ", "insufficient_evidence": false}'
    assert parse_model_output(raw) == ("Hi [E1].", False)
    fenced = '```json\n{"answer": "", "insufficient_evidence": true}\n```'
    assert parse_model_output(fenced) == ("", True)


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        '{"answer": "x"}',
        '{"answer": 1, "insufficient_evidence": false}',
        '{"answer": "", "insufficient_evidence": "yes"}',
    ],
)
def test_parse_model_output_rejects_bad_shapes(raw: str) -> None:
    with pytest.raises(InvalidModelOutput):
        parse_model_output(raw)


def test_validate_citations_grounded_answer_orders_and_dedupes_ids() -> None:
    parsed = validate_citations(
        '{"answer": "A [E2]. B [E1] and [E2].", "insufficient_evidence": false}',
        ["E1", "E2", "E3"],
    )
    assert parsed.answer == "A [E2]. B [E1] and [E2]."
    assert parsed.insufficient_evidence is False
    assert parsed.evidence_ids == ("E2", "E1")


def test_validate_citations_refusal_is_normalized() -> None:
    parsed = validate_citations(
        '{"answer": "I think maybe [E9]", "insufficient_evidence": true}',
        ["E1"],
    )
    assert parsed.answer == REFUSAL_MESSAGE
    assert parsed.insufficient_evidence is True
    assert parsed.evidence_ids == ()


def test_validate_citations_rejects_missing_or_unknown_markers() -> None:
    with pytest.raises(InvalidCitations):
        validate_citations(
            '{"answer": "No marker here.", "insufficient_evidence": false}',
            ["E1"],
        )
    with pytest.raises(InvalidCitations):
        validate_citations(
            '{"answer": "Answer [E9].", "insufficient_evidence": false}',
            ["E1"],
        )


def test_validate_citations_rejects_empty_non_refusal() -> None:
    with pytest.raises(InvalidModelOutput):
        validate_citations('{"answer": "  ", "insufficient_evidence": false}', ["E1"])
