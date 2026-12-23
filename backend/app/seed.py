"""Seed the StudyLoop demo notebook with a small, self-contained study loop.

Usage::

    python -m app.seed                 # seed the default demo notebook
    python -m app.seed --title "Demo"  # seed a differently titled notebook
    python -m app.seed --quiet         # no summary output on success
    python -m app.seed --reset         # replace notebooks with this exact title

The seed is idempotent: on a rerun it creates nothing new. ``--reset`` deletes
only notebooks whose title exactly matches ``--title`` (their sources, quiz,
attempts, flashcards, notes, conversations, and agent traces cascade) and then
seeds the canonical demo state again.

Everything goes through the service layer with the configured provider (no
HTTP calls): three markdown sources from ``app/demo_corpus/``, one
five-question medium quiz titled "Photosynthesis check", three sample learner
attempts (two correct, one incorrect), five unreviewed flashcards, and one
agent note recorded through the real study harness (which also persists the
run trace and its conversation). The seed never invents review ratings; the
flashcards stay due until the learner rates them.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from psycopg import AsyncConnection

from app.agent.runner import run_agent_chat
from app.agent.trace import list_runs
from app.api.schemas import SourceCreate
from app.config import Settings
from app.db import Database
from app.errors import InputError
from app.providers.base import Provider
from app.providers.factory import build_provider
from app.rag.text import first_heading
from app.services.generation import generate_flashcards, generate_quiz
from app.services.grading import grade_answer
from app.services.ingest import create_source
from app.services.notebooks import (
    as_uuid,
    create_notebook,
    get_notebook,
    list_notebooks,
)
from app.services.study import (
    get_progress,
    get_quiz,
    list_flashcards,
    list_notes,
    list_quizzes,
)

DEFAULT_TITLE = "Photosynthesis & Respiration"
MAX_TITLE_CHARS = 200

CORPUS_DIR = Path(__file__).resolve().parent / "demo_corpus"
CORPUS_FILES = (
    "photosynthesis-notes.md",
    "cellular-respiration.md",
    "study-techniques.md",
)

QUIZ_TITLE = "Photosynthesis check"
QUIZ_QUESTION_COUNT = 5
QUIZ_DIFFICULTY = "medium"

FLASHCARD_COUNT = 5
SAMPLE_ATTEMPT_COUNT = 3

AGENT_MESSAGE = "Write a short note about photosynthesis and where it takes place."


@dataclass(frozen=True)
class CorpusDocument:
    """One demo corpus document paired with the source title it seeds."""

    filename: str
    title: str
    text: str


def load_corpus_documents() -> list[CorpusDocument]:
    """Load the bundled demo corpus in its fixed seed order."""
    documents: list[CorpusDocument] = []
    for filename in CORPUS_FILES:
        path = CORPUS_DIR / filename
        text = path.read_text(encoding="utf-8")
        title = first_heading(text) or path.stem
        documents.append(CorpusDocument(filename=filename, title=title, text=text))
    return documents


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.seed",
        description="Idempotently seed the StudyLoop demo notebook using the service layer.",
    )
    parser.add_argument(
        "--title",
        default=DEFAULT_TITLE,
        help=f'Notebook title to seed (default: "{DEFAULT_TITLE}").',
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete notebooks whose title exactly matches --title before seeding.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress the summary printed on success.",
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(argv)
    title = args.title.strip()
    if not title:
        parser.error("--title must not be empty.")
    if len(title) > MAX_TITLE_CHARS:
        parser.error(f"--title must be at most {MAX_TITLE_CHARS} characters.")
    return argparse.Namespace(title=title, reset=bool(args.reset), quiet=bool(args.quiet))


async def _delete_notebooks(conn: AsyncConnection, title: str) -> int:
    """Delete notebooks with the exact title; child rows cascade."""
    async with conn.transaction():
        cursor = await conn.execute("DELETE FROM notebooks WHERE title = %s", (title,))
        deleted = cursor.rowcount or 0
    return max(0, int(deleted))


async def _find_notebook(conn: AsyncConnection, title: str) -> Mapping[str, Any] | None:
    """Return the oldest notebook with this exact title, if any."""
    matches = [item for item in await list_notebooks(conn) if item.get("title") == title]
    if not matches:
        return None
    return min(matches, key=lambda item: (str(item.get("created_at") or ""), str(item["id"])))


async def _quiz_answer_keys(conn: AsyncConnection, quiz_id: str) -> list[dict[str, Any]]:
    """Read answer keys of the seeded quiz so sample answers can be crafted.

    This is a read-only lookup used only to decide what the sample learner
    types. Attempts themselves are always recorded through ``grade_answer``
    with ``source="learner"``, which computes mastery and grading provenance.
    """
    cursor = await conn.execute(
        """
        SELECT id, ordinal, kind, options, correct_option, reference_answer
        FROM quiz_questions
        WHERE quiz_id = %s
        ORDER BY ordinal ASC, id ASC
        """,
        (as_uuid(quiz_id),),
    )
    return [dict(row) for row in await cursor.fetchall()]


def wrong_short_answer(reference: str) -> str:
    """Pick a plausible single-word answer that shares no term with ``reference``.

    The demo grader scores a short answer by reference-term overlap, so a
    candidate that is not one of the reference's tokens always grades
    incorrect. The fallback word is never part of a seeded reference answer.
    """
    reference_terms = set(re.findall(r"[a-z0-9]+", reference.lower()))
    for candidate in ("mitochondria", "chloroplasts", "photosynthesis"):
        if candidate not in reference_terms:
            return candidate
    return "zzzz"


def _correct_answer(key: Mapping[str, Any]) -> str:
    if key["kind"] == "mcq":
        options = [str(option) for option in key["options"]]
        return options[int(key["correct_option"])]
    return str(key["reference_answer"]).strip()


def _wrong_answer(key: Mapping[str, Any]) -> str:
    if key["kind"] == "mcq":
        options = [str(option) for option in key["options"]]
        correct_index = int(key["correct_option"])
        return options[(correct_index + 1) % len(options)]
    return wrong_short_answer(str(key["reference_answer"]))


def build_attempt_plan(
    answer_keys: Sequence[Mapping[str, Any]],
) -> list[tuple[str, str, bool]]:
    """Return up to three ``(question_id, answer, expected_correct)`` samples.

    The mix is: one correct multiple-choice answer, one incorrect answer
    (a short question when available, otherwise another multiple-choice
    question), then one more correct answer. Only answerable questions are
    considered, and each question is answered at most once.
    """
    mcqs = [
        key
        for key in answer_keys
        if key.get("kind") == "mcq"
        and isinstance(key.get("options"), list)
        and len(key["options"]) > 0
        and key.get("correct_option") is not None
        and 0 <= int(key["correct_option"]) < len(key["options"])
    ]
    shorts = [
        key
        for key in answer_keys
        if key.get("kind") == "short" and str(key.get("reference_answer") or "").strip()
    ]
    ordered = [*mcqs, *shorts]
    used: set[str] = set()
    plan: list[tuple[str, str, bool]] = []

    def add(key: Mapping[str, Any], *, correct: bool) -> None:
        question_id = str(key["id"])
        answer = _correct_answer(key) if correct else _wrong_answer(key)
        plan.append((question_id, answer, correct))
        used.add(question_id)

    if ordered:
        add(ordered[0], correct=True)
    wrong_key = next(
        (key for key in ordered if key["kind"] == "short" and str(key["id"]) not in used),
        None,
    )
    if wrong_key is None:
        wrong_key = next((key for key in mcqs if str(key["id"]) not in used), None)
    if wrong_key is not None:
        add(wrong_key, correct=False)
    next_correct = next((key for key in ordered if str(key["id"]) not in used), None)
    if next_correct is not None:
        add(next_correct, correct=True)
    return plan


async def _grade_sample_attempts(
    conn: AsyncConnection,
    notebook_id: str,
    *,
    quiz_id: str,
    provider: Provider,
    settings: Settings,
) -> tuple[int, int]:
    """Record the sample attempts; return ``(created, correct)``."""
    answer_keys = await _quiz_answer_keys(conn, quiz_id)
    plan = build_attempt_plan(answer_keys)
    if len(plan) < SAMPLE_ATTEMPT_COUNT:
        raise InputError(
            f"Expected {SAMPLE_ATTEMPT_COUNT} answerable questions for sample attempts, "
            f"found {len(plan)}."
        )
    created = 0
    correct = 0
    for question_id, answer, _expected in plan:
        attempt = await grade_answer(
            conn,
            notebook_id,
            question_id=question_id,
            answer=answer,
            provider=provider,
            settings=settings,
            source="learner",
        )
        created += 1
        if attempt.get("correct"):
            correct += 1
    return created, correct


async def seed_notebook(
    conn: AsyncConnection,
    *,
    title: str,
    provider: Provider,
    settings: Settings,
    reset: bool = False,
) -> dict[str, Any]:
    """Seed one notebook (idempotently) and return a structured summary.

    Existing notebooks are found by exact title; only missing parts are
    created. With ``reset=True`` notebooks matching the exact title are
    deleted first so the notebook is rebuilt from scratch.
    """
    cleaned_title = title.strip()
    if not cleaned_title:
        raise InputError("Notebook title must not be empty.")
    if len(cleaned_title) > MAX_TITLE_CHARS:
        raise InputError(f"Notebook title must be at most {MAX_TITLE_CHARS} characters.")

    reset_deleted = 0
    if reset:
        reset_deleted = await _delete_notebooks(conn, cleaned_title)

    existing = await _find_notebook(conn, cleaned_title)
    if existing is None:
        notebook = await create_notebook(conn, cleaned_title)
        notebook_id = str(notebook["id"])
        notebook_created = True
        # Commit so every seeded row gets its own transaction timestamp. The
        # demo corpus then keeps its canonical order in the library, evidence,
        # and UI instead of tie-breaking on random UUIDs.
        await conn.commit()
    else:
        notebook_id = str(existing["id"])
        notebook_created = False

    # --- Sources: add each bundled document only when no source has its title.
    documents = load_corpus_documents()
    notebook_detail = await get_notebook(conn, notebook_id)
    sources_by_title = {str(source["title"]): source for source in notebook_detail["sources"]}
    source_ids_by_title = {
        str(title): str(source["id"]) for title, source in sources_by_title.items()
    }
    sources_added: list[str] = []
    sources_existing: list[str] = []
    for document in documents:
        current = sources_by_title.get(document.title)
        if current is not None:
            if current.get("status") != "ready":
                raise InputError(
                    f'Source "{document.title}" exists but is not ready '
                    f"(status: {current.get('status')}). Rerun with --reset."
                )
            sources_existing.append(document.title)
            continue
        source = await create_source(
            conn,
            notebook_id,
            SourceCreate(kind="markdown", title=document.title, content=document.text),
            provider,
        )
        if source.get("status") != "ready":
            raise InputError(
                f'Source "{document.title}" failed to ingest (status: {source.get("status")}).'
            )
        await conn.commit()
        sources_added.append(document.title)
        sources_by_title[document.title] = source
        source_ids_by_title[document.title] = str(source["id"])
    # Explicit corpus order makes evidence selection deterministic even when
    # the notebook already held sources (or old rows share a timestamp).
    ordered_source_ids = [source_ids_by_title[document.title] for document in documents]

    # --- Quiz: keep an existing quiz; otherwise generate the demo quiz.
    quizzes = await list_quizzes(conn, notebook_id)
    if quizzes:
        quiz = await get_quiz(conn, notebook_id, quizzes[0]["id"])
        quiz_created = False
    else:
        quiz = await generate_quiz(
            conn,
            notebook_id,
            provider=provider,
            settings=settings,
            title=QUIZ_TITLE,
            source_ids=ordered_source_ids,
            question_count=QUIZ_QUESTION_COUNT,
            difficulty=QUIZ_DIFFICULTY,
        )
        quiz_created = True
    quiz_id = str(quiz["id"])

    # --- Sample attempts: record them only when the notebook has no attempts.
    progress_before = await get_progress(conn, notebook_id)
    attempts_created = 0
    attempts_correct = 0
    if int(progress_before["attempt_count"]) == 0:
        attempts_created, attempts_correct = await _grade_sample_attempts(
            conn,
            notebook_id,
            quiz_id=quiz_id,
            provider=provider,
            settings=settings,
        )

    # --- Flashcards: create the demo deck only when the notebook has none.
    # No review ratings are recorded; the scheduler stays untouched and every
    # new card remains due until the learner rates it.
    cards_before = await list_flashcards(conn, notebook_id)
    flashcards_created = 0
    if int(cards_before["total_count"]) == 0:
        generated_cards = await generate_flashcards(
            conn,
            notebook_id,
            provider=provider,
            settings=settings,
            source_ids=ordered_source_ids,
            count=FLASHCARD_COUNT,
        )
        flashcards_created = int(generated_cards["count"])

    # --- Agent note plus its run trace: only when no agent note or run exists.
    notes_before = await list_notes(conn, notebook_id)
    runs_before = await list_runs(conn, notebook_id, settings, limit=50)
    agent_notes_before = [note for note in notes_before if note.get("created_by") == "agent"]
    agent_run_id: str | None = None
    agent_run_status: str | None = None
    note_created = False
    if not agent_notes_before and not runs_before:
        chat = await run_agent_chat(
            conn,
            notebook_id,
            message=AGENT_MESSAGE,
            conversation_id=None,
            provider=provider,
            settings=settings,
        )
        agent_run_id = str(chat.get("run_id") or "")
        agent_run_status = str(chat.get("status") or "")
        if agent_run_status != "completed":
            raise InputError(
                "Agent run did not complete "
                f"(status: {agent_run_status}, result_kind: {chat.get('result_kind')})."
            )
        notes_after_run = await list_notes(conn, notebook_id)
        agent_notes_after_run = [
            note for note in notes_after_run if note.get("created_by") == "agent"
        ]
        if not agent_notes_after_run:
            raise InputError("Agent run completed but no agent note was written.")
        note_created = True
    elif runs_before:
        agent_run_id = str(runs_before[0]["id"])
        agent_run_status = str(runs_before[0].get("status") or "")

    # --- Final read-back so the summary reports stored state, not intentions.
    progress = await get_progress(conn, notebook_id)
    notes = await list_notes(conn, notebook_id)
    runs = await list_runs(conn, notebook_id, settings, limit=50)
    agent_notes = [note for note in notes if note.get("created_by") == "agent"]
    total_attempts = int(progress["attempt_count"])
    total_correct = int(progress["correct_count"])

    return {
        "title": cleaned_title,
        "notebook_id": notebook_id,
        "notebook_created": notebook_created,
        "reset_requested": reset,
        "reset_deleted": reset_deleted,
        "sources": {
            "added": sources_added,
            "existing": sources_existing,
            "total": len(sources_added) + len(sources_existing),
        },
        "quiz": {
            "created": quiz_created,
            "id": quiz_id,
            "title": str(quiz["title"]),
            "question_count": int(quiz["question_count"]),
        },
        "attempts": {
            "created": attempts_created,
            "created_correct": attempts_correct,
            "created_incorrect": attempts_created - attempts_correct,
            "total": total_attempts,
            "correct": total_correct,
            "incorrect": total_attempts - total_correct,
            "accuracy": progress["accuracy"],
        },
        "flashcards": {
            "created": flashcards_created,
            "total": int(progress["total_cards"]),
            "due": int(progress["due_cards"]),
        },
        "agent": {
            "note_created": note_created,
            "run_created": note_created,
            "run_id": agent_run_id,
            "run_status": agent_run_status,
            "note_count": len(agent_notes),
            "run_count": len(runs),
        },
    }


def format_summary(result: Mapping[str, Any]) -> str:
    """Render a concise human-readable summary of a seed run."""
    title = result["title"]
    if result["notebook_created"]:
        lines = [f'Seeded notebook "{title}" ({result["notebook_id"]})']
    else:
        lines = [f'Notebook "{title}" already present ({result["notebook_id"]})']
    if result["reset_requested"]:
        lines.append(f'  reset: deleted {result["reset_deleted"]} notebook(s) titled "{title}"')

    sources = result["sources"]
    source_line = (
        f"  sources: {len(sources['added'])} added, {len(sources['existing'])} already present"
    )
    if sources["added"]:
        source_line += " (" + ", ".join(sources["added"]) + ")"
    lines.append(source_line)

    quiz = result["quiz"]
    quiz_state = "created" if quiz["created"] else "existing"
    lines.append(f'  quiz: {quiz_state} "{quiz["title"]}" ({quiz["question_count"]} questions)')

    attempts = result["attempts"]
    accuracy = attempts["accuracy"]
    accuracy_text = "n/a" if accuracy is None else f"{float(accuracy) * 100:.1f}%"
    attempt_line = f"  attempts: {attempts['created']} added"
    if attempts["created"]:
        attempt_line += (
            f" ({attempts['created_correct']} correct, {attempts['created_incorrect']} incorrect)"
        )
    attempt_line += (
        f"; {attempts['total']} recorded "
        f"({attempts['correct']} correct, {attempts['incorrect']} incorrect, "
        f"accuracy {accuracy_text})"
    )
    lines.append(attempt_line)

    flashcards = result["flashcards"]
    lines.append(
        f"  flashcards: {flashcards['created']} added; "
        f"{flashcards['total']} total, {flashcards['due']} due (no review ratings recorded)"
    )

    agent = result["agent"]
    if agent["note_created"]:
        lines.append(
            f"  agent note: created (run {agent['run_id']}, {agent['run_status']}); "
            f"{agent['note_count']} agent note(s), {agent['run_count']} run(s)"
        )
    else:
        lines.append(
            f"  agent note: existing ({agent['note_count']} agent note(s), "
            f"{agent['run_count']} run(s))"
        )
    return "\n".join(lines)


async def _run_seed(args: argparse.Namespace) -> dict[str, Any]:
    settings = Settings()
    provider = build_provider(settings)
    database = Database(settings.database_url)
    await database.open()
    try:
        async with database.connection() as conn:
            return await seed_notebook(
                conn,
                title=args.title,
                provider=provider,
                settings=settings,
                reset=args.reset,
            )
    finally:
        await database.close()


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        result = asyncio.run(_run_seed(args))
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report and exit non-zero.
        print(f"seed failed: {exc}", file=sys.stderr)
        return 1
    if not args.quiet:
        print(format_summary(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
