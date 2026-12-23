"""DB-backed integration checks for the idempotent demo seed (``app.seed``).

Run with ``make test-integration``. Exercises ``seed_notebook`` against the
Compose database with the deterministic demo provider: a fresh notebook gets
the canonical demo state (3 sources, one 5-question quiz, 3 graded sample
attempts, 5 due flashcards with no review ratings, one agent note plus its
completed run), reruns create nothing, partial state is filled in, and
``--reset`` rebuilds only the exact matching title. Every notebook created here
is prefixed ``itest-seed-`` and removed at teardown.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import AsyncConnection

from app.agent.trace import get_run, list_runs
from app.api.schemas import SourceCreate
from app.config import Settings
from app.db import Database
from app.providers.demo import DemoProvider
from app.seed import QUIZ_TITLE, load_corpus_documents, seed_notebook
from app.services.ingest import create_source
from app.services.notebooks import create_notebook, get_notebook
from app.services.study import (
    get_progress,
    get_quiz,
    list_flashcards,
    list_notes,
    list_quizzes,
)

DATABASE_URL = os.environ.get("STUDYLOOP_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="STUDYLOOP_TEST_DATABASE_URL is not set"),
]

SOURCE_TITLES = ["Photosynthesis", "Cellular Respiration", "Study Techniques"]
NOTEBOOK_PREFIX = "itest-seed-"
CANONICAL_TABLE_COUNTS = {
    "sources": 3,
    "quizzes": 1,
    "quiz_questions": 5,
    "attempts": 3,
    "flashcards": 5,
    "reviews": 0,
    "notes": 1,
    "agent_runs": 1,
    "conversations": 1,
}


def _title(label: str) -> str:
    return f"{NOTEBOOK_PREFIX}{label}-{uuid4().hex[:10]}"


def _settings() -> Settings:
    return Settings(database_url=DATABASE_URL, llm_provider="demo")


def _delete_titles(*titles: str) -> None:
    if not titles:
        return
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("DELETE FROM notebooks WHERE title = ANY(%s)", (list(titles),))
        conn.commit()


@pytest.fixture(scope="module", autouse=True)
def _cleanup_leftovers() -> Iterator[None]:
    yield
    if not DATABASE_URL:
        return
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("DELETE FROM notebooks WHERE title LIKE %s", (f"{NOTEBOOK_PREFIX}%",))
        conn.commit()


async def _notebook_count(conn: AsyncConnection, table: str, notebook_id: str) -> int:
    cursor = await conn.execute(
        f"SELECT count(*) AS n FROM {table} WHERE notebook_id = %s",
        (notebook_id,),
    )
    row = await cursor.fetchone()
    assert row is not None
    return int(row["n"])


async def _assert_counts(conn: AsyncConnection, notebook_id: str) -> None:
    """Assert the canonical row counts, including chunks matching the sources."""
    for table, expected in CANONICAL_TABLE_COUNTS.items():
        assert await _notebook_count(conn, table, notebook_id) == expected, table
    detail = await get_notebook(conn, notebook_id)
    expected_chunks = sum(int(source["chunk_count"]) for source in detail["sources"])
    assert expected_chunks > 0
    assert await _notebook_count(conn, "chunks", notebook_id) == expected_chunks


def _assert_generated_parts(result: dict[str, Any]) -> None:
    quiz = result["quiz"]
    assert quiz["created"] is True
    assert quiz["title"] == QUIZ_TITLE
    assert quiz["question_count"] == 5
    assert quiz["id"]

    attempts = result["attempts"]
    assert attempts["created"] == 3
    assert attempts["created_correct"] == 2
    assert attempts["created_incorrect"] == 1
    assert attempts["total"] == 3
    assert attempts["correct"] == 2
    assert attempts["incorrect"] == 1
    assert attempts["accuracy"] == pytest.approx(0.6667)

    assert result["flashcards"] == {"created": 5, "total": 5, "due": 5}

    agent = result["agent"]
    assert agent["note_created"] is True
    assert agent["run_created"] is True
    assert agent["run_status"] == "completed"
    assert agent["run_id"]
    assert agent["note_count"] == 1
    assert agent["run_count"] == 1


def _assert_fresh_result(result: dict[str, Any], title: str, *, reset_deleted: int = 0) -> None:
    assert result["title"] == title
    assert result["notebook_created"] is True
    assert result["reset_requested"] is (reset_deleted > 0)
    assert result["reset_deleted"] == reset_deleted
    assert result["sources"] == {"added": SOURCE_TITLES, "existing": [], "total": 3}
    _assert_generated_parts(result)


def _assert_rerun_result(result: dict[str, Any], title: str, first: dict[str, Any]) -> None:
    assert result["title"] == title
    assert result["notebook_created"] is False
    assert result["reset_requested"] is False
    assert result["reset_deleted"] == 0
    assert result["sources"] == {"added": [], "existing": SOURCE_TITLES, "total": 3}

    assert result["quiz"]["created"] is False
    assert result["quiz"]["id"] == first["quiz"]["id"]
    assert result["quiz"]["question_count"] == 5

    attempts = result["attempts"]
    assert attempts["created"] == 0
    assert attempts["created_correct"] == 0
    assert attempts["created_incorrect"] == 0
    assert attempts["total"] == 3
    assert attempts["correct"] == 2
    assert attempts["incorrect"] == 1
    assert attempts["accuracy"] == pytest.approx(0.6667)

    assert result["flashcards"] == {"created": 0, "total": 5, "due": 5}

    agent = result["agent"]
    assert agent["note_created"] is False
    assert agent["run_created"] is False
    assert agent["run_id"] == first["agent"]["run_id"]
    assert agent["note_count"] == 1
    assert agent["run_count"] == 1


async def _assert_canonical_state(
    conn: AsyncConnection,
    title: str,
    notebook_id: str,
    result: dict[str, Any],
    settings: Settings,
) -> None:
    detail = await get_notebook(conn, notebook_id)
    assert detail["title"] == title
    assert [source["title"] for source in detail["sources"]] == SOURCE_TITLES
    assert all(source["status"] == "ready" for source in detail["sources"])
    assert all(int(source["chunk_count"]) > 0 for source in detail["sources"])

    # One five-question medium quiz; public payloads never leak answer keys.
    quizzes = await list_quizzes(conn, notebook_id)
    assert [quiz["id"] for quiz in quizzes] == [result["quiz"]["id"]]
    quiz = await get_quiz(conn, notebook_id, quizzes[0]["id"])
    assert quiz["title"] == QUIZ_TITLE
    assert quiz["difficulty"] == "medium"
    assert quiz["question_count"] == 5
    assert [question["ordinal"] for question in quiz["questions"]] == [1, 2, 3, 4, 5]
    question_ids = {question["id"] for question in quiz["questions"]}
    for question in quiz["questions"]:
        assert question["prompt"].strip()
        assert question["kind"] in {"mcq", "short"}
        assert question["evidence_chunk_ids"]
        assert "correct_option" not in question
        assert "reference_answer" not in question
        assert "explanation" not in question
        if question["kind"] == "mcq":
            assert len(question["options"]) >= 2
            assert all(str(option).strip() for option in question["options"])
        else:
            assert question["options"] == []

    # Sample attempts feed progress and mastery; unanswered concepts stay at 0.
    progress = await get_progress(conn, notebook_id)
    assert progress["quiz_count"] == 1
    assert progress["attempt_count"] == 3
    assert progress["correct_count"] == 2
    assert progress["accuracy"] == pytest.approx(0.6667)
    assert progress["total_cards"] == 5
    assert progress["due_cards"] == 5
    concepts = progress["concepts"]
    assert sum(concept["attempt_count"] for concept in concepts) == 3
    assert sum(concept["correct_count"] for concept in concepts) == 2
    assert sum(concept["due_cards"] for concept in concepts) == 5
    assert any(concept["attempt_count"] > 0 for concept in concepts)
    for concept in concepts:
        expected_mastery = (
            round(concept["correct_count"] / concept["attempt_count"], 4)
            if concept["attempt_count"]
            else 0.0
        )
        assert concept["mastery"] == pytest.approx(expected_mastery)

    recent = progress["recent_attempts"]
    assert len(recent) == 3
    assert {attempt["question_id"] for attempt in recent} <= question_ids
    assert all(attempt["source"] == "learner" for attempt in recent)
    assert all(attempt["graded_by"] in {"mcq", "exact", "model"} for attempt in recent)
    assert sum(1 for attempt in recent if attempt["correct"]) == 2

    # Grade provenance: MCQs are graded by option, short answers by exact match
    # or the model; a wrong seeded short answer is model-graded with score 0.
    cursor = await conn.execute(
        """
        SELECT a.user_answer, a.correct, a.score, a.graded_by, a.source,
               q.kind, q.options, q.correct_option, q.reference_answer
        FROM attempts a
        JOIN quiz_questions q ON q.id = a.question_id
        WHERE a.notebook_id = %s
        """,
        (notebook_id,),
    )
    attempts = [dict(row) for row in await cursor.fetchall()]
    assert len(attempts) == 3
    assert {attempt["source"] for attempt in attempts} == {"learner"}
    assert sum(1 for attempt in attempts if attempt["correct"]) == 2
    for attempt in attempts:
        if attempt["kind"] == "mcq":
            options = [str(option) for option in attempt["options"]]
            correct_text = options[int(attempt["correct_option"])]
            assert attempt["graded_by"] == "mcq"
            expected_correct = attempt["user_answer"].strip() == correct_text
            assert bool(attempt["correct"]) is expected_correct
            assert attempt["score"] == (1.0 if expected_correct else 0.0)
        else:
            assert attempt["graded_by"] in {"exact", "model"}
            if attempt["graded_by"] == "exact":
                assert attempt["correct"] is True
                assert attempt["score"] == 1.0
            if not attempt["correct"]:
                assert attempt["graded_by"] == "model"
                assert attempt["score"] == 0.0

    # Flashcards stay due with no review ratings: the FSRS scheduler is untouched.
    cards = await list_flashcards(conn, notebook_id)
    assert cards["total_count"] == 5
    assert cards["due_count"] == 5
    assert len(cards["cards"]) == 5
    for card in cards["cards"]:
        assert card["front"].strip()
        assert card["back"].strip()
        assert card["evidence_chunk_ids"]
        assert card["due"] is True
        assert card["state"] == 1
        assert card["reps"] == 0
        assert card["lapses"] == 0
        assert card["last_review_at"] is None
    assert await _notebook_count(conn, "reviews", notebook_id) == 0

    # One agent note with resolvable citations and one completed run trace.
    notes = await list_notes(conn, notebook_id)
    assert len(notes) == 1
    note = notes[0]
    assert note["created_by"] == "agent"
    assert note["run_id"] == result["agent"]["run_id"]
    assert note["content"].strip()
    assert note["citations"]
    assert set(note["evidence_chunk_ids"]) == {
        citation["chunk_id"] for citation in note["citations"]
    }
    for citation in note["citations"]:
        assert citation["source_title"] in SOURCE_TITLES
        cursor = await conn.execute(
            "SELECT count(*) AS n FROM chunks WHERE id = %s AND notebook_id = %s",
            (citation["chunk_id"], notebook_id),
        )
        row = await cursor.fetchone()
        assert row is not None
        assert int(row["n"]) == 1

    runs = await list_runs(conn, notebook_id, settings)
    assert len(runs) == 1
    run_summary = runs[0]
    assert run_summary["id"] == result["agent"]["run_id"]
    assert run_summary["status"] == "completed"
    assert run_summary["result_kind"] == "study_action"
    assert run_summary["model"]
    assert int(run_summary["step_count"]) >= 1
    assert int(run_summary["tool_call_count"]) >= 1
    run = await get_run(conn, notebook_id, run_summary["id"], settings)
    assert run["status"] == "completed"
    assert run["error_code"] is None
    # step_count counts model steps; the trace also stores tool and final steps.
    assert len(run["steps"]) >= int(run["step_count"])
    assert len(run["tool_calls"]) == int(run["tool_call_count"])
    assert any(step["kind"] == "model" for step in run["steps"])
    assert all(call["status"] == "ok" for call in run["tool_calls"])


async def _fresh_then_rerun(title: str) -> None:
    settings = _settings()
    provider = DemoProvider()
    database = Database(DATABASE_URL)
    await database.open()
    try:
        async with database.connection() as conn:
            first = await seed_notebook(conn, title=title, provider=provider, settings=settings)
            _assert_fresh_result(first, title)
            notebook_id = str(first["notebook_id"])
            await _assert_canonical_state(conn, title, notebook_id, first, settings)
            await _assert_counts(conn, notebook_id)

            second = await seed_notebook(conn, title=title, provider=provider, settings=settings)
            _assert_rerun_result(second, title, first)
            await _assert_canonical_state(conn, title, notebook_id, first, settings)
            await _assert_counts(conn, notebook_id)
            await conn.rollback()
    finally:
        await database.close()


async def _partial_then_complete(title: str) -> None:
    settings = _settings()
    provider = DemoProvider()
    database = Database(DATABASE_URL)
    await database.open()
    try:
        async with database.connection() as conn:
            notebook = await create_notebook(conn, title)
            notebook_id = str(notebook["id"])
            await conn.commit()
            existing_document = load_corpus_documents()[0]
            await create_source(
                conn,
                notebook_id,
                SourceCreate(
                    kind="markdown",
                    title=existing_document.title,
                    content=existing_document.text,
                ),
                provider,
            )
            await conn.commit()

            first = await seed_notebook(conn, title=title, provider=provider, settings=settings)
            assert first["notebook_created"] is False
            assert first["sources"] == {
                "added": ["Cellular Respiration", "Study Techniques"],
                "existing": ["Photosynthesis"],
                "total": 3,
            }
            _assert_generated_parts(first)
            await _assert_canonical_state(conn, title, notebook_id, first, settings)
            await _assert_counts(conn, notebook_id)

            second = await seed_notebook(conn, title=title, provider=provider, settings=settings)
            _assert_rerun_result(second, title, first)
            await _assert_counts(conn, notebook_id)
            await conn.rollback()
    finally:
        await database.close()


async def _reset_only_touches_matching_title(title: str, sibling_title: str) -> None:
    settings = _settings()
    provider = DemoProvider()
    database = Database(DATABASE_URL)
    await database.open()
    try:
        async with database.connection() as conn:
            first = await seed_notebook(conn, title=title, provider=provider, settings=settings)
            _assert_fresh_result(first, title)
            old_id = str(first["notebook_id"])

            sibling = await create_notebook(conn, sibling_title)
            sibling_id = str(sibling["id"])
            await conn.commit()

            rebuilt = await seed_notebook(
                conn,
                title=title,
                provider=provider,
                settings=settings,
                reset=True,
            )
            assert rebuilt["reset_requested"] is True
            assert rebuilt["reset_deleted"] == 1
            assert rebuilt["notebook_created"] is True
            new_id = str(rebuilt["notebook_id"])
            assert new_id != old_id
            _assert_fresh_result(rebuilt, title, reset_deleted=1)

            # The old notebook and its children were deleted (cascade).
            cursor = await conn.execute(
                "SELECT count(*) AS n FROM notebooks WHERE id = %s", (old_id,)
            )
            row = await cursor.fetchone()
            assert row is not None and int(row["n"]) == 0
            cursor = await conn.execute(
                "SELECT count(*) AS n FROM sources WHERE notebook_id = %s", (old_id,)
            )
            row = await cursor.fetchone()
            assert row is not None and int(row["n"]) == 0

            # The sibling notebook and the rebuilt notebook are the only ones.
            cursor = await conn.execute(
                "SELECT count(*) AS n FROM notebooks WHERE id = %s", (sibling_id,)
            )
            row = await cursor.fetchone()
            assert row is not None and int(row["n"]) == 1
            cursor = await conn.execute(
                "SELECT count(*) AS n FROM notebooks WHERE title = %s", (title,)
            )
            row = await cursor.fetchone()
            assert row is not None and int(row["n"]) == 1

            await _assert_canonical_state(conn, title, new_id, rebuilt, settings)
            await _assert_counts(conn, new_id)

            again = await seed_notebook(conn, title=title, provider=provider, settings=settings)
            _assert_rerun_result(again, title, rebuilt)
            await _assert_counts(conn, new_id)
            await conn.rollback()
    finally:
        await database.close()


def test_seed_creates_canonical_demo_state_and_rerun_is_a_noop() -> None:
    title = _title("fresh")
    try:
        asyncio.run(_fresh_then_rerun(title))
    finally:
        _delete_titles(title)


def test_seed_fills_missing_sources_and_parts_only() -> None:
    title = _title("partial")
    try:
        asyncio.run(_partial_then_complete(title))
    finally:
        _delete_titles(title)


def test_seed_reset_rebuilds_only_the_matching_title() -> None:
    title = _title("reset")
    sibling_title = _title("sibling")
    try:
        asyncio.run(_reset_only_touches_matching_title(title, sibling_title))
    finally:
        _delete_titles(title, sibling_title)
