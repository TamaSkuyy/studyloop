"""Offline unit tests for M2 study services (no database, no network).

Covers FSRS scheduling wrappers, cost estimation, response parsing/validation
for grounded generation and grading, and deterministic grading helpers. The
DB-backed service flows live in ``test_m2_integration.py``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.config import Settings
from app.errors import InputError
from app.services import fsrs, grading, study
from app.services.generation import (
    parse_flashcard_response,
    parse_json_object,
    parse_quiz_response,
)

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
E1 = str(uuid4())
E2 = str(uuid4())
FOREIGN = str(uuid4())


# ---------------------------------------------------------------------------
# FSRS
# ---------------------------------------------------------------------------


def test_rating_names_and_validation() -> None:
    assert fsrs.RATINGS == {1: "again", 2: "hard", 3: "good", 4: "easy"}
    assert fsrs.RATING_NAMES == fsrs.RATINGS
    assert fsrs.rating_name(1) == "again"
    assert fsrs.rating_name(4) == "easy"
    for invalid in (0, 5, -1, "3", 2.0, True, None):
        with pytest.raises(InputError):
            fsrs.rating_name(invalid)  # type: ignore[arg-type]


def test_new_card_is_due_immediately_with_no_reviews() -> None:
    fields = fsrs.new_card_fields(NOW)
    assert fields == {
        "state": 1,
        "step": 0,
        "stability": None,
        "difficulty": None,
        "due_at": NOW,
        "last_review_at": None,
        "reps": 0,
        "lapses": 0,
    }
    assert fsrs.initial_state(NOW) == fields
    snapshot = fsrs.state_from_row(fields)
    assert snapshot["state"] == 1
    assert snapshot["step"] == 0
    assert snapshot["due_at"] == NOW.isoformat()
    assert snapshot["last_review_at"] is None
    assert snapshot["reps"] == 0 and snapshot["lapses"] == 0


def test_good_again_and_easy_transitions() -> None:
    # First "good" on a new card stays in learning step 1.
    card, before, after, interval = fsrs.schedule(fsrs.new_card_fields(NOW), 3, NOW)
    assert before["state"] == 1 and before["step"] == 0
    assert after["state"] == 1 and after["step"] == 1
    assert after["reps"] == 1 and after["lapses"] == 0
    assert after["last_review_at"] == NOW.isoformat()
    assert interval == pytest.approx(10 / 1440, abs=1e-4)
    assert after["due_at"] == (NOW + timedelta(minutes=10)).isoformat()

    # Second "good" graduates the card to review; step becomes None.
    card2, before2, after2, interval2 = fsrs.schedule(after, 3, NOW + timedelta(minutes=10))
    assert before2["step"] == 1 and before2["reps"] == 1
    assert after2["state"] == 2 and after2["step"] is None
    assert after2["reps"] == 2 and after2["lapses"] == 0
    assert interval2 == pytest.approx(2.0)
    assert after2["due_at"] == (NOW + timedelta(minutes=10) + timedelta(days=2)).isoformat()

    # "Again" on a review card moves it to relearning and counts a lapse.
    card3, before3, after3, interval3 = fsrs.schedule(after2, 1, NOW + timedelta(days=1))
    assert before3["state"] == 2 and before3["lapses"] == 0
    assert after3["state"] == 3 and after3["step"] == 0
    assert after3["reps"] == 3 and after3["lapses"] == 1
    assert interval3 == pytest.approx(10 / 1440, abs=1e-4)


def test_easy_on_new_card_goes_to_review() -> None:
    _, before, after, interval = fsrs.schedule(fsrs.new_card_fields(NOW), 4, NOW)
    assert before["state"] == 1
    assert after["state"] == 2 and after["step"] is None
    assert after["reps"] == 1 and after["lapses"] == 0
    assert interval == pytest.approx(8.0)
    assert after["due_at"] == (NOW + timedelta(days=8)).isoformat()


def test_schedule_accepts_state_snapshots_and_is_deterministic() -> None:
    snapshot = fsrs.state_from_row(
        {"fsrs_state": 1, "fsrs_step": 0, "due_at": NOW, "reps": 0, "lapses": 0}
    )
    first = fsrs.schedule(snapshot, 4, NOW)
    second = fsrs.schedule(snapshot, 4, NOW)
    assert first[2] == second[2]
    assert first[3] == second[3]
    assert first[1]["due_at"] == NOW.isoformat()


def test_schedule_rejects_unknown_rating() -> None:
    with pytest.raises(InputError):
        fsrs.schedule(fsrs.new_card_fields(NOW), 0, NOW)
    with pytest.raises(InputError):
        fsrs.schedule(fsrs.new_card_fields(NOW), 5, NOW)


# ---------------------------------------------------------------------------
# Cost estimation
# ---------------------------------------------------------------------------


def test_estimate_cost_usd_none_without_prices() -> None:
    settings = Settings(_env_file=None)
    assert settings.price_input_usd_per_1m == 0.0
    assert settings.price_output_usd_per_1m == 0.0
    usage = {"input_tokens": 1000, "output_tokens": 500}
    assert study.estimate_cost_usd(usage, settings) is None
    assert study.estimate_cost_usd({}, settings) is None
    assert study.estimate_cost_usd(None, settings) is None  # type: ignore[arg-type]


def test_estimate_cost_usd_computes_with_price_table() -> None:
    settings = Settings(
        _env_file=None,
        price_input_usd_per_1m=2.0,
        price_output_usd_per_1m=4.0,
    )
    usage = {"input_tokens": 250_000, "output_tokens": 100_000}
    # 250k * $2/M + 100k * $4/M = 0.5 + 0.4
    assert study.estimate_cost_usd(usage, settings) == 0.9
    # Prompt/completion keys from raw provider usage are accepted too.
    raw = {"prompt_tokens": 250_000, "completion_tokens": 100_000, "total_tokens": 350_000}
    assert study.estimate_cost_usd(raw, settings) == 0.9
    # Zero usage with a price table still yields 0.0 (cost is known, not null).
    assert study.estimate_cost_usd({}, settings) == 0.0
    # Rounding to 6 decimals.
    tiny = {"input_tokens": 1, "output_tokens": 0}
    assert study.estimate_cost_usd(tiny, settings) == 2e-06
    odd = {
        "input_tokens": 1234,
        "output_tokens": 567,
    }
    assert study.estimate_cost_usd(odd, settings) == round(1234 * 2.0 / 1e6 + 567 * 4.0 / 1e6, 6)


# ---------------------------------------------------------------------------
# Grading helpers
# ---------------------------------------------------------------------------


def test_normalize_answer() -> None:
    assert grading.normalize_answer("  Chlorophyll  ") == "chlorophyll"
    assert grading.normalize_answer("Chlorophyll.") == "chlorophyll"
    assert grading.normalize_answer('"Chlorophyll"') == "chlorophyll"
    assert grading.normalize_answer("Plants  use   sunlight.") == "plants use sunlight"
    assert grading.normalize_answer("...") == ""
    assert grading.normalize_answer("") == ""


def test_select_mcq_option() -> None:
    options = ["Sunlight", "Water", "Chlorophyll", "Soil"]
    assert grading.select_mcq_option("0", options) == 0
    assert grading.select_mcq_option("2", options) == 2
    assert grading.select_mcq_option("A", options) == 0
    assert grading.select_mcq_option("c", options) == 2
    assert grading.select_mcq_option("Chlorophyll", options) == 2
    assert grading.select_mcq_option("  Chlorophyll  ", options) == 2
    assert grading.select_mcq_option("4", options) is None
    assert grading.select_mcq_option("E", options) is None
    assert grading.select_mcq_option("", options) is None
    assert grading.select_mcq_option("Unknown", options) is None
    assert grading.select_mcq_option("A", ["only one", "two"]) == 0
    assert grading.select_mcq_option("2", ["only one", "two"]) is None


def test_parse_grade_response_validation() -> None:
    valid = {"correct": True, "score": 0.85, "feedback": " Good answer. "}
    assert grading.parse_grade_response(json.dumps(valid)) == {
        "correct": True,
        "score": 0.85,
        "feedback": "Good answer.",
    }
    assert grading.parse_grade_response(
        '```json\n{"correct": false, "score": 0, "feedback": "No."}\n```'
    ) == {
        "correct": False,
        "score": 0.0,
        "feedback": "No.",
    }
    # Threshold is 0.6: exactly 0.6 is correct.
    assert (
        grading.parse_grade_response(json.dumps({"correct": True, "score": 0.6, "feedback": "ok"}))[
            "correct"
        ]
        is True
    )
    assert (
        grading.parse_grade_response(json.dumps({"correct": True, "score": 0.59, "feedback": "ok"}))
        is None
    )
    assert (
        grading.parse_grade_response(json.dumps({"correct": False, "score": 0.8, "feedback": "ok"}))
        is None
    )
    assert (
        grading.parse_grade_response(json.dumps({"correct": True, "score": 1.2, "feedback": "ok"}))
        is None
    )
    assert (
        grading.parse_grade_response(json.dumps({"correct": True, "score": True, "feedback": "ok"}))
        is None
    )
    assert (
        grading.parse_grade_response(json.dumps({"correct": True, "score": 0.9, "feedback": "  "}))
        is None
    )
    assert grading.parse_grade_response(json.dumps({"correct": True, "score": 0.9})) is None
    assert grading.parse_grade_response("not json") is None
    assert grading.parse_grade_response(None) is None
    assert grading.parse_grade_response("[]") is None


# ---------------------------------------------------------------------------
# Generation response parsing
# ---------------------------------------------------------------------------


def test_parse_json_object_handles_fences_and_garbage() -> None:
    assert parse_json_object('{"a": 1}') == {"a": 1}
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('```\n{"a": 2}\n```') == {"a": 2}
    assert parse_json_object('prefix {"a": 1}') is None
    assert parse_json_object("[1, 2]") is None
    assert parse_json_object("") is None
    assert parse_json_object(None) is None
    assert parse_json_object("{not json}") is None


def _valid_mcq() -> dict:
    return {
        "kind": "mcq",
        "prompt": "What captures light energy?",
        "options": ["Chlorophyll", "Water", "Soil", "Oxygen"],
        "answer_index": 0,
        "explanation": "Chlorophyll absorbs light.",
        "concept": "Photosynthesis",
        "evidence_chunk_ids": [E1],
    }


def _valid_short() -> dict:
    return {
        "kind": "short",
        "prompt": "What do plants use to capture sunlight?",
        "reference_answer": "Chlorophyll",
        "explanation": "The source says chlorophyll converts sunlight.",
        "concept": "Photosynthesis",
        "evidence_chunk_ids": [E2],
    }


def test_parse_quiz_response_accepts_grounded_items() -> None:
    payload = {
        "title": "  Photosynthesis Quiz  ",
        "questions": [_valid_mcq(), _valid_short()],
    }
    parsed = parse_quiz_response(json.dumps(payload), [E1, E2])
    assert parsed is not None
    assert parsed["title"] == "Photosynthesis Quiz"
    assert parsed["rejected"] == 0
    assert len(parsed["questions"]) == 2
    mcq, short = parsed["questions"]
    assert mcq == {
        "kind": "mcq",
        "prompt": "What captures light energy?",
        "options": ["Chlorophyll", "Water", "Soil", "Oxygen"],
        "correct_option": 0,
        "reference_answer": None,
        "explanation": "Chlorophyll absorbs light.",
        "concept": "Photosynthesis",
        "evidence_chunk_ids": [E1],
    }
    assert short["kind"] == "short"
    assert short["options"] == []
    assert short["correct_option"] is None
    assert short["reference_answer"] == "Chlorophyll"
    assert short["evidence_chunk_ids"] == [E2]


def test_parse_quiz_response_rejects_ungrounded_and_invalid_items() -> None:
    ungrounded = {**_valid_mcq(), "evidence_chunk_ids": [FOREIGN]}
    mixed_citations = {**_valid_mcq(), "evidence_chunk_ids": [FOREIGN, E1]}
    bad_options = {**_valid_mcq(), "options": ["Same", "Same", "Other", "Fourth"]}
    bad_count = {**_valid_mcq(), "options": ["Only", "Two", "Three"]}
    bad_index = {**_valid_mcq(), "answer_index": 4}
    missing_explanation = {**_valid_mcq(), "explanation": "  "}
    missing_reference = {**_valid_short(), "reference_answer": None}
    non_question = "not-an-object"
    payload = {
        "questions": [
            ungrounded,
            mixed_citations,
            bad_options,
            bad_count,
            bad_index,
            missing_explanation,
            missing_reference,
            non_question,
        ]
    }
    parsed = parse_quiz_response(json.dumps(payload), [E1, E2])
    assert parsed is not None
    # Only the mixed-citation item survives: its foreign id is dropped and the
    # allowed E1 citation keeps it grounded.
    assert parsed["rejected"] == 7
    assert len(parsed["questions"]) == 1
    assert parsed["questions"][0]["evidence_chunk_ids"] == [E1]
    # The mixed item kept only its allowed citation.
    single = parse_quiz_response(json.dumps({"questions": [mixed_citations]}), [E1, E2])
    assert single is not None
    assert single["rejected"] == 0
    assert single["questions"][0]["evidence_chunk_ids"] == [E1]


def test_parse_quiz_response_malformed_and_title_truncation() -> None:
    assert parse_quiz_response("garbage", [E1]) is None
    assert parse_quiz_response(json.dumps({"no_questions": []}), [E1]) is None
    assert parse_quiz_response("[]", [E1]) is None
    long_title = "T" * 300
    parsed = parse_quiz_response(
        json.dumps({"title": long_title, "questions": [_valid_mcq()]}), [E1]
    )
    assert parsed is not None
    assert len(parsed["title"]) == 120


def test_parse_flashcard_response() -> None:
    good = {
        "front": "What captures light?",
        "back": "Chlorophyll.",
        "concept": "  Photosynthesis  ",
        "evidence_chunk_ids": [E1],
    }
    ungrounded = {**good, "evidence_chunk_ids": [FOREIGN]}
    missing_back = {**good, "back": "  "}
    payload = {"cards": [good, ungrounded, missing_back, 3]}
    parsed = parse_flashcard_response(json.dumps(payload), [E1])
    assert parsed is not None
    assert parsed["rejected"] == 3
    assert parsed["cards"] == [
        {
            "front": "What captures light?",
            "back": "Chlorophyll.",
            "concept": "Photosynthesis",
            "evidence_chunk_ids": [E1],
        }
    ]
    assert parse_flashcard_response("nope", [E1]) is None
    assert parse_flashcard_response(json.dumps({"cards": {}}), [E1]) is None


def test_parse_flashcard_response_normalizes_concept() -> None:
    payload = {
        "cards": [
            {
                "front": "F",
                "back": "B",
                "concept": "   ",
                "evidence_chunk_ids": [E1],
            },
            {
                "front": "F2",
                "back": "B2",
                "concept": "C" * 200,
                "evidence_chunk_ids": [E1],
            },
        ]
    }
    parsed = parse_flashcard_response(json.dumps(payload), [E1])
    assert parsed is not None
    assert parsed["cards"][0]["concept"] == "General"
    assert len(parsed["cards"][1]["concept"]) == 80
