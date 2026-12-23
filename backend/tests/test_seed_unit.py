"""Offline checks for the demo seed corpus, CLI arguments, and attempt planning.

DB-backed seed behaviour lives in ``test_seed_integration.py``; these tests do
not touch Postgres or the network.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.seed import (
    AGENT_MESSAGE,
    CORPUS_DIR,
    CORPUS_FILES,
    DEFAULT_TITLE,
    FLASHCARD_COUNT,
    MAX_TITLE_CHARS,
    QUIZ_DIFFICULTY,
    QUIZ_QUESTION_COUNT,
    QUIZ_TITLE,
    SAMPLE_ATTEMPT_COUNT,
    build_attempt_plan,
    format_summary,
    load_corpus_documents,
    parse_args,
    wrong_short_answer,
)

EXPECTED_TITLES = ["Photosynthesis", "Cellular Respiration", "Study Techniques"]
EXPECTED_HEADINGS = {
    "photosynthesis-notes.md": {"Overview", "Light Reactions", "Calvin Cycle", "Pigments"},
    "cellular-respiration.md": {"Overview", "ATP", "Glycolysis", "Krebs", "Fermentation"},
    "study-techniques.md": {
        "Repetition",
        "Retrieval",
        "Interleaving",
        "Elaboration",
        "Planning",
    },
}
DISTINCT_FACTS = {
    "photosynthesis-notes.md": ("thylakoid", "chlorophyll", "RuBisCO", "photosystem"),
    "cellular-respiration.md": ("Glycolysis", "Krebs", "pyruvate", "mitochondrial matrix"),
    "study-techniques.md": (
        "forgetting curve",
        "Interleaving",
        "Elaboration",
        "Retrieval practice",
    ),
}


# --- Corpus -----------------------------------------------------------------


def test_corpus_files_exist_in_fixed_seed_order() -> None:
    documents = load_corpus_documents()
    assert [document.filename for document in documents] == list(CORPUS_FILES)
    assert [document.title for document in documents] == EXPECTED_TITLES
    assert sorted(path.name for path in CORPUS_DIR.glob("*.md")) == sorted(CORPUS_FILES)
    for document in documents:
        assert document.text == (CORPUS_DIR / document.filename).read_text(encoding="utf-8")
        assert document.text.strip()


@pytest.mark.parametrize("document", load_corpus_documents(), ids=lambda doc: doc.filename)
def test_documents_are_markdown_lessons_with_enough_prose(document: Any) -> None:
    lines = document.text.splitlines()
    assert lines[0] == f"# {document.title}"
    headings = {line[3:].strip() for line in lines if line.startswith("## ")}
    assert EXPECTED_HEADINGS[document.filename] <= headings
    assert not document.text.startswith("---")

    blocks = [block.strip() for block in document.text.split("\n\n") if block.strip()]
    prose = [block for block in blocks if not block.startswith("#")]
    assert len(prose) >= 5
    for block in prose:
        assert len(block.split()) >= 8
        assert block.endswith((".", "!", "?"))


@pytest.mark.parametrize("document", load_corpus_documents(), ids=lambda doc: doc.filename)
def test_document_word_counts_are_demo_sized(document: Any) -> None:
    words = len(document.text.split())
    assert 600 <= words <= 900


def test_documents_cover_distinct_facts() -> None:
    documents = {document.filename: document.text.lower() for document in load_corpus_documents()}
    for filename, facts in DISTINCT_FACTS.items():
        assert filename in documents
        for fact in facts:
            assert fact.lower() in documents[filename], f"{filename} should mention {fact!r}"
            for other_filename, other_text in documents.items():
                if other_filename != filename:
                    assert fact.lower() not in other_text, (
                        f"{fact!r} belongs to {filename}, not {other_filename}"
                    )


# --- Constants and CLI arguments -------------------------------------------


def test_demo_constants_match_the_contract() -> None:
    assert DEFAULT_TITLE == "Photosynthesis & Respiration"
    assert QUIZ_TITLE == "Photosynthesis check"
    assert QUIZ_QUESTION_COUNT == 5
    assert QUIZ_DIFFICULTY == "medium"
    assert FLASHCARD_COUNT == 5
    assert SAMPLE_ATTEMPT_COUNT == 3
    assert "photosynthesis" in AGENT_MESSAGE.lower()


def test_parse_args_defaults() -> None:
    args = parse_args([])
    assert args.title == DEFAULT_TITLE
    assert args.reset is False
    assert args.quiet is False


def test_parse_args_strips_title_and_parses_flags() -> None:
    args = parse_args(["--title", "  Custom Notebook  ", "--reset", "--quiet"])
    assert args.title == "Custom Notebook"
    assert args.reset is True
    assert args.quiet is True


def test_parse_args_accepts_max_length_title() -> None:
    title = "x" * MAX_TITLE_CHARS
    assert parse_args(["--title", title]).title == title


@pytest.mark.parametrize(
    "argv",
    [
        ["--title", "   "],
        ["--title", "x" * (MAX_TITLE_CHARS + 1)],
        ["--unknown-flag"],
    ],
)
def test_parse_args_rejects_invalid_input(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        parse_args(argv)
    assert excinfo.value.code == 2


# --- Sample attempt planning ------------------------------------------------


def _mcq(
    question_id: str,
    *,
    correct: int = 0,
    options: tuple[str, ...] = ("alpha", "beta", "gamma"),
) -> dict[str, Any]:
    return {
        "id": question_id,
        "kind": "mcq",
        "options": list(options),
        "correct_option": correct,
        "reference_answer": None,
    }


def _short(question_id: str, reference: str = "chloroplasts") -> dict[str, Any]:
    return {
        "id": question_id,
        "kind": "short",
        "options": [],
        "correct_option": None,
        "reference_answer": reference,
    }


def test_build_attempt_plan_mixes_correct_and_incorrect_answers() -> None:
    keys = [_mcq("q1", correct=1), _short("q2", "chloroplasts"), _mcq("q3", correct=0)]
    plan = build_attempt_plan(keys)
    assert plan == [
        ("q1", "beta", True),
        ("q2", "mitochondria", False),
        ("q3", "alpha", True),
    ]
    assert len({question_id for question_id, _, _ in plan}) == 3
    assert [expected for _, _, expected in plan] == [True, False, True]


def test_build_attempt_plan_without_short_questions_uses_mcq_for_wrong_answer() -> None:
    keys = [
        _mcq("q1", correct=0, options=("A", "B", "C")),
        _mcq("q2", correct=1, options=("A", "B", "C")),
        _mcq("q3", correct=2, options=("A", "B", "C")),
    ]
    plan = build_attempt_plan(keys)
    assert plan == [("q1", "A", True), ("q2", "C", False), ("q3", "C", True)]
    assert {question_id for question_id, _, _ in plan} == {"q1", "q2", "q3"}


def test_build_attempt_plan_skips_unanswerable_questions() -> None:
    keys = [
        {
            "id": "bad-mcq",
            "kind": "mcq",
            "options": ["A", "B"],
            "correct_option": 5,
            "reference_answer": None,
        },
        {
            "id": "empty-short",
            "kind": "short",
            "options": [],
            "correct_option": None,
            "reference_answer": "   ",
        },
        _mcq("good", correct=0, options=("one", "two")),
    ]
    assert build_attempt_plan(keys) == [("good", "one", True)]


def test_build_attempt_plan_stops_when_fewer_than_three_questions_are_answerable() -> None:
    keys = [
        _mcq("m1", correct=1, options=("A", "B")),
        _short("s1", "pyruvate"),
        {
            "id": "m2",
            "kind": "mcq",
            "options": [],
            "correct_option": 0,
            "reference_answer": None,
        },
    ]
    plan = build_attempt_plan(keys)
    assert plan == [("m1", "B", True), ("s1", "mitochondria", False)]


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("chloroplasts", "mitochondria"),
        ("mitochondria", "chloroplasts"),
        ("photosynthesis", "mitochondria"),
        ("mitochondria chloroplasts photosynthesis", "zzzz"),
    ],
)
def test_wrong_short_answer_shares_no_term_with_the_reference(
    reference: str, expected: str
) -> None:
    answer = wrong_short_answer(reference)
    assert answer == expected
    reference_terms = set(re.findall(r"[a-z0-9]+", reference.lower()))
    assert answer not in reference_terms


# --- Summary formatting -----------------------------------------------------


def _fresh_result() -> dict[str, Any]:
    return {
        "title": "Photosynthesis & Respiration",
        "notebook_id": "11111111-1111-1111-1111-111111111111",
        "notebook_created": True,
        "reset_requested": False,
        "reset_deleted": 0,
        "sources": {
            "added": ["Photosynthesis", "Cellular Respiration", "Study Techniques"],
            "existing": [],
            "total": 3,
        },
        "quiz": {
            "created": True,
            "id": "22222222-2222-2222-2222-222222222222",
            "title": "Photosynthesis check",
            "question_count": 5,
        },
        "attempts": {
            "created": 3,
            "created_correct": 2,
            "created_incorrect": 1,
            "total": 3,
            "correct": 2,
            "incorrect": 1,
            "accuracy": 0.6667,
        },
        "flashcards": {"created": 5, "total": 5, "due": 5},
        "agent": {
            "note_created": True,
            "run_created": True,
            "run_id": "run-1",
            "run_status": "completed",
            "note_count": 1,
            "run_count": 1,
        },
    }


def test_format_summary_fresh_seed() -> None:
    summary = format_summary(_fresh_result())
    assert summary.splitlines() == [
        'Seeded notebook "Photosynthesis & Respiration" (11111111-1111-1111-1111-111111111111)',
        "  sources: 3 added, 0 already present"
        " (Photosynthesis, Cellular Respiration, Study Techniques)",
        '  quiz: created "Photosynthesis check" (5 questions)',
        "  attempts: 3 added (2 correct, 1 incorrect); "
        "3 recorded (2 correct, 1 incorrect, accuracy 66.7%)",
        "  flashcards: 5 added; 5 total, 5 due (no review ratings recorded)",
        "  agent note: created (run run-1, completed); 1 agent note(s), 1 run(s)",
    ]


def test_format_summary_rerun_and_reset() -> None:
    result = _fresh_result()
    result.update(notebook_created=False, reset_requested=True, reset_deleted=2)
    result["sources"] = {
        "added": [],
        "existing": ["Photosynthesis", "Cellular Respiration", "Study Techniques"],
        "total": 3,
    }
    result["quiz"] = {**result["quiz"], "created": False}
    result["attempts"] = {
        **result["attempts"],
        "created": 0,
        "created_correct": 0,
        "created_incorrect": 0,
        "accuracy": None,
    }
    result["flashcards"] = {"created": 0, "total": 5, "due": 5}
    result["agent"] = {
        "note_created": False,
        "run_created": False,
        "run_id": "run-1",
        "run_status": "completed",
        "note_count": 1,
        "run_count": 1,
    }
    assert format_summary(result).splitlines() == [
        'Notebook "Photosynthesis & Respiration" already present'
        " (11111111-1111-1111-1111-111111111111)",
        '  reset: deleted 2 notebook(s) titled "Photosynthesis & Respiration"',
        "  sources: 0 added, 3 already present",
        '  quiz: existing "Photosynthesis check" (5 questions)',
        "  attempts: 0 added; 3 recorded (2 correct, 1 incorrect, accuracy n/a)",
        "  flashcards: 0 added; 5 total, 5 due (no review ratings recorded)",
        "  agent note: existing (1 agent note(s), 1 run(s))",
    ]


def test_format_summary_handles_unknown_accuracy() -> None:
    result = _fresh_result()
    result["attempts"] = {
        **result["attempts"],
        "created": 0,
        "created_correct": 0,
        "created_incorrect": 0,
        "total": 0,
        "correct": 0,
        "incorrect": 0,
        "accuracy": None,
    }
    assert "0 recorded (0 correct, 0 incorrect, accuracy n/a)" in format_summary(result)
