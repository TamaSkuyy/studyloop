"""End-to-end M2 integration checks against the Compose database.

Run with ``make test-integration``. Exercises quiz/flashcard generation,
grading, FSRS review scheduling, notes with resolved citations and redaction,
source pagination, and the agent HTTP routes. No network or API keys are
required: the deterministic demo provider and scripted providers are used.
Every notebook created here is prefixed ``itest-m2-`` and removed at teardown.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.api.deps import get_provider
from app.config import Settings
from app.main import create_app
from app.migrate import migrate
from app.providers.base import ChatResult, ProviderError
from app.providers.demo import DemoProvider

DATABASE_URL = os.environ.get("STUDYLOOP_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="STUDYLOOP_TEST_DATABASE_URL is not set"),
]

NOTE = (
    "Plants convert sunlight into chemical energy using chlorophyll in their leaves.\n\n"
    "Chlorophyll absorbs light energy and transfers it to the reaction centers.\n\n"
    "Cells release energy from glucose during cellular respiration.\n\n"
    "Water moves through the xylem and evaporates from the stomata of the leaf.\n\n"
    "Seeds absorb water and begin to grow when temperature and oxygen are sufficient.\n"
)
SECOND_NOTE = (
    "# Respiration\n\n"
    "Cells release energy from glucose during cellular respiration.\n\n"
    "Mitochondria produce most of the cell's ATP.\n"
)
LONG_NOTE = (
    "# Photosynthesis\n\n"
    "Plants convert sunlight into chemical energy using chlorophyll in their leaves.\n\n"
    "# Respiration\n\n"
    "Cells release energy from glucose during cellular respiration.\n\n"
    "# Transpiration\n\n"
    "Water moves through the xylem and evaporates from the stomata of the leaf.\n\n"
    "# Germination\n\n"
    "Seeds absorb water and begin to grow when temperature and oxygen are sufficient.\n\n"
    "# Tropism\n\n"
    "Plants grow toward light through phototropism and toward gravity through gravitropism.\n"
)
AGENT_QUESTION = "What do plants use to convert sunlight into chemical energy?"

QUIZ_DETAIL_KEYS = {
    "id",
    "notebook_id",
    "title",
    "difficulty",
    "source_ids",
    "concept_ids",
    "prompt_version",
    "provider",
    "model",
    "question_count",
    "rejected_count",
    "usage",
    "created_at",
    "questions",
}
QUIZ_SUMMARY_KEYS = {
    "id",
    "title",
    "difficulty",
    "question_count",
    "source_ids",
    "concept_ids",
    "prompt_version",
    "provider",
    "model",
    "created_at",
}
QUESTION_KEYS = {
    "id",
    "ordinal",
    "kind",
    "prompt",
    "options",
    "concept_id",
    "concept_name",
    "evidence_chunk_ids",
}
GRADING_KEYS = {
    "attempt_id",
    "question_id",
    "user_answer",
    "correct",
    "score",
    "feedback",
    "graded_by",
    "source",
    "evidence_chunk_ids",
    "concept_id",
    "mastery_before",
    "mastery_after",
    "correct_option",
    "correct_option_text",
    "reference_answer",
    "explanation",
    "model",
    "usage",
    "created_at",
}
CARD_KEYS = {
    "id",
    "notebook_id",
    "concept_id",
    "concept_name",
    "front",
    "back",
    "evidence_chunk_ids",
    "state",
    "step",
    "stability",
    "difficulty",
    "due_at",
    "last_review_at",
    "reps",
    "lapses",
    "created_at",
    "due",
}
REVIEW_RESPONSE_KEYS = {"flashcard", "interval_days", "due_count", "total_count"}
PROGRESS_KEYS = {
    "due_cards",
    "total_cards",
    "quiz_count",
    "attempt_count",
    "correct_count",
    "accuracy",
    "concepts",
    "recent_attempts",
}
ATTEMPT_KEYS = {
    "attempt_id",
    "quiz_id",
    "quiz_title",
    "question_id",
    "question_prompt",
    "user_answer",
    "correct",
    "score",
    "graded_by",
    "source",
    "created_at",
}
CONCEPT_KEYS = {
    "concept_id",
    "name",
    "mastery",
    "attempt_count",
    "correct_count",
    "due_cards",
    "last_attempt_at",
}
NOTE_KEYS = {
    "id",
    "notebook_id",
    "content",
    "evidence_chunk_ids",
    "citations",
    "created_by",
    "run_id",
    "created_at",
}
CITATION_KEYS = {"chunk_id", "source_id", "source_title", "heading", "ordinal", "snippet"}
SOURCE_LIST_KEYS = {"source_id", "title", "kind", "status", "chunk_count"}
SOURCE_ITEM_KEYS = {"chunk_id", "source_id", "ordinal", "heading", "text"}
CHAT_KEYS = {
    "conversation_id",
    "run_id",
    "status",
    "result_kind",
    "user_message",
    "assistant_message",
    "run",
}
RUN_SUMMARY_KEYS = {
    "id",
    "notebook_id",
    "conversation_id",
    "status",
    "result_kind",
    "model",
    "prompt_version",
    "started_at",
    "finished_at",
    "step_count",
    "tool_call_count",
    "input_tokens",
    "output_tokens",
    "latency_ms",
    "cost_usd",
    "error_code",
}

SCRIPTED_USAGE = {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def _migrated() -> None:
    assert DATABASE_URL
    migrate(DATABASE_URL)


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    assert DATABASE_URL
    settings = Settings(database_url=DATABASE_URL, llm_provider="demo", rate_limit_enabled=False)
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> Iterator[None]:
    yield
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("DELETE FROM notebooks WHERE title LIKE 'itest-m2-%'")
        conn.commit()


class _FailingProvider:
    name = "demo"
    chat_model = "demo-extractive-v1"
    embedding_model = "demo-hash-v1"
    embedding_dimensions = 384

    async def chat(self, messages: Any) -> ChatResult:
        raise ProviderError("Chat provider failed (HTTP 503).")

    async def embed(self, texts: Any) -> list[list[float]]:
        raise ProviderError("Embedding provider failed (HTTP 503).")

    async def aclose(self) -> None:
        return None


class _ScriptedProvider(DemoProvider):
    """Demo provider whose chat replies are scripted; counts calls and reports usage."""

    def __init__(self, replies: list[str]) -> None:
        super().__init__()
        self.replies = replies
        self.chat_calls = 0

    async def chat(self, messages: Any) -> ChatResult:
        self.chat_calls += 1
        reply = self.replies[min(self.chat_calls - 1, len(self.replies) - 1)]
        return ChatResult(
            content=reply,
            model=self.chat_model,
            usage=dict(SCRIPTED_USAGE),
            latency_ms=0,
        )


def _with_provider(provider: object) -> TestClient:
    assert DATABASE_URL
    settings = Settings(database_url=DATABASE_URL, llm_provider="demo", rate_limit_enabled=False)
    app = create_app(settings)
    app.dependency_overrides[get_provider] = lambda: provider
    return TestClient(app)


def _with_settings(**overrides: object) -> TestClient:
    assert DATABASE_URL
    overrides.setdefault("rate_limit_enabled", False)
    settings = Settings(database_url=DATABASE_URL, llm_provider="demo", **overrides)
    return TestClient(create_app(settings))


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _row(sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    rows = _rows(sql, params)
    return rows[0] if rows else None


def _new_notebook(client: TestClient, suffix: str) -> str:
    response = client.post("/api/notebooks", json={"title": f"itest-m2-{suffix}"})
    assert response.status_code == 201, response.text
    notebook_id: str = response.json()["id"]
    return notebook_id


def _add_source(
    client: TestClient,
    notebook_id: str,
    *,
    title: str = "Photosynthesis notes",
    content: str = NOTE,
) -> dict[str, Any]:
    response = client.post(
        f"/api/notebooks/{notebook_id}/sources",
        json={"kind": "markdown", "title": title, "content": content},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    assert body["status"] == "ready", body
    assert body["chunk_count"] >= 1, body
    return body


def _source_chunk_ids(source_id: str) -> list[str]:
    rows = _rows(
        "SELECT id::text AS id FROM chunks WHERE source_id = %s ORDER BY ordinal, id",
        (source_id,),
    )
    return [row["id"] for row in rows]


def _notebook_chunk_ids(notebook_id: str) -> list[str]:
    rows = _rows(
        "SELECT id::text AS id FROM chunks WHERE notebook_id = %s ORDER BY ordinal, id",
        (notebook_id,),
    )
    return [row["id"] for row in rows]


def _create_quiz(
    client: TestClient, notebook_id: str, *, question_count: int = 2
) -> dict[str, Any]:
    response = client.post(
        f"/api/notebooks/{notebook_id}/quizzes",
        json={"question_count": question_count},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _quiz_payload(
    evidence_ids: list[str],
    *,
    count: int = 1,
    title: str | None = None,
) -> str:
    """A valid short-question quiz payload citing exactly ``evidence_ids``."""

    questions = [
        {
            "kind": "short",
            "prompt": f"Question {index + 1}: fill in the blank.",
            "reference_answer": f"term{index + 1}",
            "explanation": "Stated in the source.",
            "concept": "Retry concept",
            "evidence_chunk_ids": list(evidence_ids),
        }
        for index in range(count)
    ]
    payload: dict[str, object] = {"questions": questions}
    if title is not None:
        payload["title"] = title
    return json.dumps(payload)


def _flashcard_payload(
    front: str, evidence_ids: list[str], *, concept: str = "Retry concept"
) -> str:
    return json.dumps(
        {
            "cards": [
                {
                    "front": front,
                    "back": "Backed by the source sentence.",
                    "concept": concept,
                    "evidence_chunk_ids": list(evidence_ids),
                }
            ]
        }
    )


# ---------------------------------------------------------------------------
# Quiz generation and public shapes
# ---------------------------------------------------------------------------


def test_quiz_generation_grounding_and_public_shapes(client: TestClient) -> None:
    notebook_id = _new_notebook(client, "quiz")
    source = _add_source(client, notebook_id)
    chunk_ids = _source_chunk_ids(source["id"])
    assert len(chunk_ids) == 1

    created = client.post(
        f"/api/notebooks/{notebook_id}/quizzes",
        json={"question_count": 2, "difficulty": "easy"},
    )
    assert created.status_code == 201, created.text
    quiz = created.json()
    assert set(quiz) == QUIZ_DETAIL_KEYS
    assert quiz["notebook_id"] == notebook_id
    assert quiz["title"] == "Quiz: Photosynthesis notes"
    assert quiz["difficulty"] == "easy"
    assert quiz["prompt_version"] == "m2-quiz-v1"
    assert quiz["provider"] == "demo"
    assert quiz["model"] == "demo-extractive-v1"
    assert quiz["source_ids"] == [source["id"]]
    assert quiz["concept_ids"] == []
    assert quiz["question_count"] == 2
    assert quiz["rejected_count"] == 0
    assert set(quiz["usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}
    assert quiz["usage"]["prompt_tokens"] > 0
    questions = quiz["questions"]
    assert [question["ordinal"] for question in questions] == [1, 2]
    assert [question["kind"] for question in questions] == ["mcq", "short"]
    for question in questions:
        assert set(question) == QUESTION_KEYS
        assert question["prompt"].startswith("Fill in the blank: ")
        assert question["evidence_chunk_ids"] == [chunk_ids[0]]
        assert question["concept_id"] and question["concept_name"]
    mcq, short = questions
    assert len(mcq["options"]) == 4 and len(set(mcq["options"])) == 4
    assert short["options"] == []

    # Stored rows match the public response and keep only grounded evidence ids.
    stored_questions = _rows(
        "SELECT ordinal, kind, evidence_chunk_ids, concept_id::text AS concept_id "
        "FROM quiz_questions WHERE quiz_id = %s ORDER BY ordinal",
        (quiz["id"],),
    )
    assert [row["ordinal"] for row in stored_questions] == [1, 2]
    assert [row["kind"] for row in stored_questions] == ["mcq", "short"]
    for row in stored_questions:
        assert row["evidence_chunk_ids"] == [chunk_ids[0]]
    stored_quiz = _row(
        "SELECT source_ids, prompt_version, usage FROM quizzes WHERE id = %s",
        (quiz["id"],),
    )
    assert stored_quiz is not None
    assert stored_quiz["source_ids"] == [source["id"]]
    assert stored_quiz["prompt_version"] == "m2-quiz-v1"
    assert set(stored_quiz["usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}

    # List and detail agree on the quiz; all public fields are present.
    listed = client.get(f"/api/notebooks/{notebook_id}/quizzes")
    assert listed.status_code == 200
    assert set(listed.json()) == {"quizzes"}
    summaries = listed.json()["quizzes"]
    assert len(summaries) == 1
    assert set(summaries[0]) == QUIZ_SUMMARY_KEYS
    assert summaries[0]["id"] == quiz["id"]
    assert summaries[0]["question_count"] == 2
    detail = client.get(f"/api/notebooks/{notebook_id}/quizzes/{quiz['id']}")
    assert detail.status_code == 200
    assert detail.json() == quiz

    # Notebook scoping and 404s.
    other = _new_notebook(client, "quiz-other")
    assert client.get(f"/api/notebooks/{other}/quizzes").json() == {"quizzes": []}
    foreign_detail = client.get(f"/api/notebooks/{other}/quizzes/{quiz['id']}")
    assert foreign_detail.status_code == 404
    assert foreign_detail.json() == {"detail": "Quiz not found."}
    assert client.get(
        f"/api/notebooks/{other}/quizzes/00000000-0000-0000-0000-0000000000aa"
    ).json() == {"detail": "Quiz not found."}
    missing_notebook = client.get("/api/notebooks/00000000-0000-0000-0000-0000000000aa/quizzes")
    assert missing_notebook.status_code == 404
    assert missing_notebook.json() == {"detail": "Notebook not found."}


# ---------------------------------------------------------------------------
# Generation filters, scoping, and limits
# ---------------------------------------------------------------------------


def test_generation_filters_scoping_and_limits(client: TestClient) -> None:
    empty = _new_notebook(client, "empty")
    no_source_quiz = client.post(f"/api/notebooks/{empty}/quizzes", json={"question_count": 1})
    assert no_source_quiz.status_code == 422
    assert no_source_quiz.json() == {
        "detail": "Add a ready source before generating study material."
    }
    no_source_cards = client.post(f"/api/notebooks/{empty}/flashcards", json={"count": 1})
    assert no_source_cards.status_code == 422
    assert no_source_cards.json() == {
        "detail": "Add a ready source before generating study material."
    }

    notebook_id = _new_notebook(client, "filters")
    first = _add_source(client, notebook_id, title="Photosynthesis notes", content=NOTE)
    second = _add_source(client, notebook_id, title="Respiration notes", content=SECOND_NOTE)
    second_chunks = _source_chunk_ids(second["id"])
    assert second_chunks

    other = _new_notebook(client, "filters-other")
    foreign_source = _add_source(client, other, title="Foreign notes", content=NOTE)
    foreign_quiz = _create_quiz(client, other, question_count=1)
    foreign_concept = foreign_quiz["questions"][0]["concept_id"]

    # Malformed ids fail schema validation; well-formed unknown/foreign ids 404.
    assert (
        client.post(
            f"/api/notebooks/{notebook_id}/quizzes", json={"source_ids": ["not-a-uuid"]}
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/notebooks/{notebook_id}/quizzes", json={"concept_ids": ["not-a-uuid"]}
        ).status_code
        == 422
    )
    unknown_source = client.post(
        f"/api/notebooks/{notebook_id}/quizzes", json={"source_ids": [str(uuid4())]}
    )
    assert unknown_source.status_code == 404
    assert unknown_source.json() == {"detail": "Source not found."}
    foreign_source_post = client.post(
        f"/api/notebooks/{notebook_id}/quizzes", json={"source_ids": [foreign_source["id"]]}
    )
    assert foreign_source_post.status_code == 404
    assert foreign_source_post.json() == {"detail": "Source not found."}
    unknown_concept = client.post(
        f"/api/notebooks/{notebook_id}/quizzes", json={"concept_ids": [str(uuid4())]}
    )
    assert unknown_concept.status_code == 404
    assert unknown_concept.json() == {"detail": "Concept not found."}
    foreign_concept_post = client.post(
        f"/api/notebooks/{notebook_id}/quizzes", json={"concept_ids": [foreign_concept]}
    )
    assert foreign_concept_post.status_code == 404
    assert foreign_concept_post.json() == {"detail": "Concept not found."}
    assert client.post(
        f"/api/notebooks/{notebook_id}/flashcards", json={"source_ids": [foreign_source["id"]]}
    ).json() == {"detail": "Source not found."}
    assert client.post(
        f"/api/notebooks/{notebook_id}/flashcards", json={"concept_ids": [foreign_concept]}
    ).json() == {"detail": "Concept not found."}
    missing_notebook = client.post(
        "/api/notebooks/00000000-0000-0000-0000-0000000000aa/quizzes",
        json={"question_count": 1},
    )
    assert missing_notebook.status_code == 404
    assert missing_notebook.json() == {"detail": "Notebook not found."}

    # Invalid option values fail request validation before generation.
    for payload in (
        {"question_count": 0},
        {"question_count": 21},
        {"difficulty": "impossible"},
    ):
        assert client.post(f"/api/notebooks/{notebook_id}/quizzes", json=payload).status_code == 422
    assert (
        client.post(f"/api/notebooks/{notebook_id}/flashcards", json={"count": 0}).status_code
        == 422
    )
    assert (
        client.post(f"/api/notebooks/{notebook_id}/flashcards", json={"count": 21}).status_code
        == 422
    )

    # Source filter: only the requested source contributes evidence, and the
    # fallback title uses that source.
    filtered = client.post(
        f"/api/notebooks/{notebook_id}/quizzes",
        json={"source_ids": [second["id"]], "question_count": 2},
    )
    assert filtered.status_code == 201, filtered.text
    filtered_quiz = filtered.json()
    assert filtered_quiz["source_ids"] == [second["id"]]
    assert filtered_quiz["title"] == "Quiz: Respiration notes"
    assert filtered_quiz["question_count"] == 2
    for question in filtered_quiz["questions"]:
        assert set(question["evidence_chunk_ids"]) <= set(second_chunks)

    # Concept filter + explicit title hint; the concept is reused by id.
    base_quiz = _create_quiz(client, notebook_id, question_count=2)
    concept_id = base_quiz["questions"][0]["concept_id"]
    focused = client.post(
        f"/api/notebooks/{notebook_id}/quizzes",
        json={
            "title": "Concept focus",
            "source_ids": [first["id"]],
            "concept_ids": [concept_id],
            "question_count": 1,
        },
    )
    assert focused.status_code == 201, focused.text
    focused_quiz = focused.json()
    assert focused_quiz["title"] == "Concept focus"
    assert focused_quiz["concept_ids"] == [concept_id]
    assert focused_quiz["source_ids"] == [first["id"]]
    assert focused_quiz["questions"][0]["concept_id"] == concept_id
    assert focused_quiz["questions"][0]["evidence_chunk_ids"] == _source_chunk_ids(first["id"])

    # Flashcard source filter.
    filtered_cards = client.post(
        f"/api/notebooks/{notebook_id}/flashcards",
        json={"source_ids": [second["id"]], "count": 1},
    )
    assert filtered_cards.status_code == 201, filtered_cards.text
    cards_body = filtered_cards.json()
    assert cards_body["count"] == 1
    assert set(cards_body["flashcards"][0]["evidence_chunk_ids"]) <= set(second_chunks)

    # Configured caps are enforced before any provider call or DB write.
    with _with_settings(quiz_max_questions=1, flashcard_max_count=1) as capped:
        too_many_questions = capped.post(
            f"/api/notebooks/{notebook_id}/quizzes", json={"question_count": 2}
        )
        too_many_cards = capped.post(f"/api/notebooks/{notebook_id}/flashcards", json={"count": 2})
    assert too_many_questions.status_code == 422
    assert too_many_questions.json() == {"detail": "question_count must be between 1 and 1."}
    assert too_many_cards.status_code == 422
    assert too_many_cards.json() == {"detail": "count must be between 1 and 1."}


# ---------------------------------------------------------------------------
# Grading, mastery, and progress
# ---------------------------------------------------------------------------


def test_grading_mcq_short_exact_model_and_progress(client: TestClient) -> None:
    notebook_id = _new_notebook(client, "grading")
    _add_source(client, notebook_id)
    quiz = _create_quiz(client, notebook_id, question_count=2)
    mcq, short = quiz["questions"]
    assert mcq["kind"] == "mcq" and short["kind"] == "short"

    mcq_row = _row(
        "SELECT correct_option FROM quiz_questions WHERE id = %s",
        (mcq["id"],),
    )
    assert mcq_row is not None
    answer_index = int(mcq_row["correct_option"])
    correct_text = mcq["options"][answer_index]
    wrong_letter = "abcd"[(answer_index + 1) % 4]
    short_row = _row(
        "SELECT reference_answer FROM quiz_questions WHERE id = %s",
        (short["id"],),
    )
    assert short_row is not None
    reference_answer = short_row["reference_answer"]
    assert reference_answer

    def grade(question_id: str, answer: str) -> dict[str, Any]:
        response = client.post(
            f"/api/notebooks/{notebook_id}/quizzes/{quiz['id']}/grade",
            json={"question_id": question_id, "answer": answer},
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        assert set(body) == GRADING_KEYS
        return body

    # 1) Correct MCQ by option text: deterministic, no provider involvement.
    first = grade(mcq["id"], correct_text)
    assert first["attempt_id"]
    assert first["question_id"] == mcq["id"]
    assert first["user_answer"] == correct_text
    assert first["correct"] is True and first["score"] == 1.0
    assert first["graded_by"] == "mcq" and first["source"] == "learner"
    assert first["feedback"] == f"Correct. The answer is {correct_text}."
    assert first["correct_option"] == answer_index
    assert first["correct_option_text"] == correct_text
    assert first["reference_answer"] is None
    assert first["evidence_chunk_ids"] == mcq["evidence_chunk_ids"]
    assert first["concept_id"] == mcq["concept_id"]
    assert first["model"] == "" and first["usage"] == {}
    assert first["mastery_before"] == 0.0
    assert first["mastery_after"] == 1.0

    # 2) Incorrect MCQ by lowercase option letter: no provider call.
    second = grade(mcq["id"], wrong_letter)
    assert second["correct"] is False and second["score"] == 0.0
    assert second["graded_by"] == "mcq"
    assert second["user_answer"] == wrong_letter
    assert second["feedback"] == f"Incorrect. The correct answer is {correct_text}."
    assert second["mastery_before"] == 1.0
    assert second["mastery_after"] == 0.5

    # 3) Correct MCQ by zero-based option index accepted as text.
    third = grade(mcq["id"], str(answer_index))
    assert third["correct"] is True and third["score"] == 1.0
    assert third["graded_by"] == "mcq"
    assert third["user_answer"] == str(answer_index)
    assert third["mastery_before"] == 0.5
    assert third["mastery_after"] == 0.6667

    # 4) Short answer matching the reference exactly: deterministic "exact".
    fourth = grade(short["id"], reference_answer)
    assert fourth["graded_by"] == "exact"
    assert fourth["correct"] is True and fourth["score"] == 1.0
    assert fourth["feedback"] == "Matches the reference answer."
    assert fourth["model"] == "" and fourth["usage"] == {}
    assert fourth["reference_answer"] == reference_answer
    assert fourth["concept_id"] == short["concept_id"]
    assert fourth["mastery_before"] == 0.6667
    assert fourth["mastery_after"] == 0.75

    # 5) Short answer graded by the demo model path: wrong paraphrase.
    fifth = grade(short["id"], "I am not sure about this one at all.")
    assert fifth["graded_by"] == "model"
    assert fifth["correct"] is False and fifth["score"] == 0.0
    assert fifth["feedback"]
    assert fifth["model"] == "demo-extractive-v1"
    assert set(fifth["usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}
    assert fifth["mastery_before"] == 0.75
    assert fifth["mastery_after"] == 0.6

    # 6) Short answer graded by the demo model path: right paraphrase.
    paraphrase = f"I think the answer is {reference_answer} exactly."
    sixth = grade(short["id"], paraphrase)
    assert sixth["graded_by"] == "model"
    assert sixth["correct"] is True and sixth["score"] == 1.0
    assert sixth["model"] == "demo-extractive-v1"
    assert sixth["mastery_before"] == 0.6
    assert sixth["mastery_after"] == 0.6667

    # Progress aggregates attempts, concepts, and recent attempt summaries.
    progress = client.get(f"/api/notebooks/{notebook_id}/progress")
    assert progress.status_code == 200
    body = progress.json()
    assert set(body) == PROGRESS_KEYS
    assert body["quiz_count"] == 1
    assert body["attempt_count"] == 6
    assert body["correct_count"] == 4
    assert body["accuracy"] == 0.6667
    assert body["total_cards"] == 0 and body["due_cards"] == 0
    concepts = {concept["concept_id"]: concept for concept in body["concepts"]}
    concept = concepts[short["concept_id"]]
    assert set(concept) == CONCEPT_KEYS
    assert concept["attempt_count"] == 6 and concept["correct_count"] == 4
    assert concept["mastery"] == 0.6667
    assert concept["due_cards"] == 0
    assert concept["last_attempt_at"] is not None
    recent = body["recent_attempts"]
    assert len(recent) == 5
    for attempt in recent:
        assert set(attempt) == ATTEMPT_KEYS
        assert attempt["quiz_id"] == quiz["id"]
        assert attempt["quiz_title"] == quiz["title"]
    assert recent[0]["user_answer"] == paraphrase
    assert recent[0]["question_id"] == short["id"]
    assert [attempt["attempt_id"] for attempt in recent] == [
        sixth["attempt_id"],
        fifth["attempt_id"],
        fourth["attempt_id"],
        third["attempt_id"],
        second["attempt_id"],
    ]

    # DB evidence: six attempts in order and one mastery row with exact counts.
    attempts = _rows(
        "SELECT graded_by, correct, concept_id::text AS concept_id, user_answer "
        "FROM attempts WHERE notebook_id = %s ORDER BY created_at ASC, id ASC",
        (notebook_id,),
    )
    assert [attempt["graded_by"] for attempt in attempts] == [
        "mcq",
        "mcq",
        "mcq",
        "exact",
        "model",
        "model",
    ]
    assert [attempt["correct"] for attempt in attempts] == [
        True,
        False,
        True,
        True,
        False,
        True,
    ]
    assert all(attempt["concept_id"] == short["concept_id"] for attempt in attempts)
    mastery = _row(
        "SELECT mastery, attempt_count, correct_count FROM concept_mastery WHERE concept_id = %s",
        (short["concept_id"],),
    )
    assert mastery is not None
    assert float(mastery["mastery"]) == 0.6667
    assert mastery["attempt_count"] == 6 and mastery["correct_count"] == 4


def test_grading_scoping_and_validation(client: TestClient) -> None:
    notebook_id = _new_notebook(client, "grading-errors")
    _add_source(client, notebook_id)
    quiz = _create_quiz(client, notebook_id, question_count=2)
    mcq, short = quiz["questions"]
    second_quiz = _create_quiz(client, notebook_id, question_count=1)
    other_question = second_quiz["questions"][0]

    other = _new_notebook(client, "grading-foreign")
    _add_source(client, other)
    foreign_quiz = _create_quiz(client, other, question_count=1)
    foreign_question = foreign_quiz["questions"][0]

    def post_grade(
        target_notebook: str,
        quiz_id: str,
        payload: dict[str, Any],
    ) -> Any:
        return client.post(
            f"/api/notebooks/{target_notebook}/quizzes/{quiz_id}/grade",
            json=payload,
        )

    # A question belonging to another quiz of the same notebook is not found.
    wrong_quiz = post_grade(
        notebook_id,
        quiz["id"],
        {"question_id": other_question["id"], "answer": "anything"},
    )
    assert wrong_quiz.status_code == 404
    assert wrong_quiz.json() == {"detail": "Question not found."}

    # Unknown / foreign / malformed question ids and quiz paths.
    for question_id, quiz_id, target, expected in (
        (str(uuid4()), quiz["id"], notebook_id, "Question not found."),
        (foreign_question["id"], quiz["id"], notebook_id, "Question not found."),
        (mcq["id"], str(uuid4()), notebook_id, "Quiz not found."),
        (mcq["id"], foreign_quiz["id"], notebook_id, "Quiz not found."),
    ):
        response = post_grade(target, quiz_id, {"question_id": question_id, "answer": "x"})
        assert response.status_code == 404
        assert response.json() == {"detail": expected}
    missing_notebook = post_grade(
        "00000000-0000-0000-0000-0000000000aa",
        quiz["id"],
        {"question_id": mcq["id"], "answer": "x"},
    )
    assert missing_notebook.status_code == 404
    assert missing_notebook.json() == {"detail": "Notebook not found."}

    # Validation failures write nothing.
    blank = post_grade(notebook_id, quiz["id"], {"question_id": short["id"], "answer": "   "})
    assert blank.status_code == 422
    overlong = post_grade(
        notebook_id,
        quiz["id"],
        {"question_id": short["id"], "answer": "x" * 2001},
    )
    assert overlong.status_code == 422
    missing_answer = post_grade(notebook_id, quiz["id"], {"question_id": short["id"]})
    assert missing_answer.status_code == 422
    bad_question_uuid = post_grade(notebook_id, quiz["id"], {"question_id": "nope", "answer": "x"})
    assert bad_question_uuid.status_code == 422

    count = _row("SELECT count(*) AS n FROM attempts WHERE notebook_id = %s", (notebook_id,))
    assert count is not None and count["n"] == 0


# ---------------------------------------------------------------------------
# Flashcards and FSRS review flow
# ---------------------------------------------------------------------------


def test_flashcards_generation_and_fsrs_review_flow(client: TestClient) -> None:
    notebook_id = _new_notebook(client, "cards")
    source = _add_source(client, notebook_id)
    chunk_ids = _source_chunk_ids(source["id"])
    assert len(chunk_ids) == 1

    created = client.post(f"/api/notebooks/{notebook_id}/flashcards", json={"count": 3})
    assert created.status_code == 201, created.text
    body = created.json()
    assert set(body) == {"flashcards", "count", "rejected_count", "usage"}
    assert body["count"] == 3 and body["rejected_count"] == 0
    assert set(body["usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}
    cards = body["flashcards"]
    assert len(cards) == 3 and len({card["id"] for card in cards}) == 3
    for card in cards:
        assert set(card) == CARD_KEYS
        assert card["notebook_id"] == notebook_id
        assert card["concept_id"] and card["concept_name"]
        assert card["front"].startswith("Fill in the blank: ")
        assert card["back"]
        assert card["evidence_chunk_ids"] == [chunk_ids[0]]
        assert card["state"] == 1 and card["step"] == 0
        assert card["stability"] is None and card["difficulty"] is None
        assert card["last_review_at"] is None
        assert card["reps"] == 0 and card["lapses"] == 0
        assert card["due"] is True
    card_ids = [card["id"] for card in cards]

    listing = client.get(f"/api/notebooks/{notebook_id}/flashcards")
    assert listing.status_code == 200
    listing_body = listing.json()
    assert set(listing_body) == {"cards", "due_count", "total_count"}
    assert listing_body["due_count"] == 3 and listing_body["total_count"] == 3
    assert {card["id"] for card in listing_body["cards"]} == set(card_ids)
    due_listing = client.get(
        f"/api/notebooks/{notebook_id}/flashcards", params={"due": True}
    ).json()
    assert due_listing["due_count"] == 3 and due_listing["total_count"] == 3
    not_due_listing = client.get(
        f"/api/notebooks/{notebook_id}/flashcards", params={"due": False}
    ).json()
    assert len(not_due_listing["cards"]) == 3

    def review(card_id: str, rating: int) -> dict[str, Any]:
        response = client.post(
            f"/api/notebooks/{notebook_id}/flashcards/{card_id}/review",
            json={"rating": rating},
        )
        assert response.status_code == 200, response.text
        payload: dict[str, Any] = response.json()
        assert set(payload) == REVIEW_RESPONSE_KEYS
        assert set(payload["flashcard"]) == CARD_KEYS
        return payload

    first_card, second_card, third_card = card_ids

    # New card + "good" stays in learning (step 1, 10 minutes).
    step1 = review(first_card, 3)
    card = step1["flashcard"]
    assert card["state"] == 1 and card["step"] == 1
    assert card["reps"] == 1 and card["lapses"] == 0
    assert card["due"] is False and card["last_review_at"] is not None
    assert step1["interval_days"] == pytest.approx(10 / 1440, abs=1e-4)
    assert step1["due_count"] == 2 and step1["total_count"] == 3

    # New card + "easy" graduates straight to review (8 days).
    easy = review(second_card, 4)
    card = easy["flashcard"]
    assert card["state"] == 2 and card["step"] is None
    assert card["reps"] == 1 and card["lapses"] == 0
    assert card["due"] is False and card["stability"] is not None
    assert easy["interval_days"] == pytest.approx(8.0)
    assert easy["due_count"] == 1 and easy["total_count"] == 3

    # New card + "again" stays in learning and counts a lapse (1 minute).
    again = review(third_card, 1)
    card = again["flashcard"]
    assert card["state"] == 1 and card["step"] == 0
    assert card["reps"] == 1 and card["lapses"] == 1
    assert card["due"] is False
    assert again["interval_days"] == pytest.approx(1 / 1440, abs=1e-4)
    assert again["due_count"] == 0 and again["total_count"] == 3

    # Second "good" on the same card graduates it to review (2 days).
    graduated = review(first_card, 3)
    card = graduated["flashcard"]
    assert card["state"] == 2 and card["step"] is None
    assert card["reps"] == 2 and card["lapses"] == 0
    assert card["due"] is False
    assert graduated["interval_days"] == pytest.approx(2.0)
    assert graduated["due_count"] == 0 and graduated["total_count"] == 3

    # "Again" on a review card moves it to relearning and increments lapses.
    relearning = review(second_card, 1)
    card = relearning["flashcard"]
    assert card["state"] == 3 and card["step"] == 0
    assert card["reps"] == 2 and card["lapses"] == 1
    assert card["due"] is False
    assert relearning["interval_days"] == pytest.approx(10 / 1440, abs=1e-4)
    assert relearning["due_count"] == 0 and relearning["total_count"] == 3

    # No cards remain due; all cards are listed with their settled FSRS state.
    due_after = client.get(f"/api/notebooks/{notebook_id}/flashcards", params={"due": True}).json()
    assert due_after == {"cards": [], "due_count": 0, "total_count": 3}
    all_after = client.get(f"/api/notebooks/{notebook_id}/flashcards").json()
    by_id = {item["id"]: item for item in all_after["cards"]}
    assert set(by_id) == set(card_ids)
    assert by_id[first_card]["state"] == 2 and by_id[first_card]["step"] is None
    assert by_id[first_card]["reps"] == 2 and by_id[first_card]["lapses"] == 0
    assert by_id[second_card]["state"] == 3 and by_id[second_card]["step"] == 0
    assert by_id[second_card]["reps"] == 2 and by_id[second_card]["lapses"] == 1
    assert by_id[third_card]["state"] == 1 and by_id[third_card]["step"] == 0
    assert by_id[third_card]["reps"] == 1 and by_id[third_card]["lapses"] == 1
    assert all(item["due"] is False for item in all_after["cards"])

    # Reviews log learner ratings and before/after snapshots in order.
    reviews = _rows(
        "SELECT flashcard_id::text AS flashcard_id, rating, state_before, state_after, "
        "interval_days FROM reviews WHERE notebook_id = %s ORDER BY reviewed_at ASC, id ASC",
        (notebook_id,),
    )
    assert [row["flashcard_id"] for row in reviews] == [
        first_card,
        second_card,
        third_card,
        first_card,
        second_card,
    ]
    assert [row["rating"] for row in reviews] == [3, 4, 1, 3, 1]
    assert [row["state_before"]["state"] for row in reviews] == [1, 1, 1, 1, 2]
    assert [row["state_after"]["state"] for row in reviews] == [1, 2, 1, 2, 3]
    assert [row["state_after"]["lapses"] for row in reviews] == [0, 0, 1, 0, 1]
    assert reviews[3]["state_before"]["state"] == 1
    assert reviews[3]["state_before"]["step"] == 1
    assert float(reviews[3]["interval_days"]) == pytest.approx(2.0)

    # Progress counts the cards but adds no attempts or quizzes.
    progress = client.get(f"/api/notebooks/{notebook_id}/progress").json()
    assert progress["quiz_count"] == 0 and progress["attempt_count"] == 0
    assert progress["correct_count"] == 0 and progress["accuracy"] is None
    assert progress["total_cards"] == 3 and progress["due_cards"] == 0
    assert progress["concepts"]
    for concept in progress["concepts"]:
        assert set(concept) == CONCEPT_KEYS
        assert concept["mastery"] == 0.0
        assert concept["attempt_count"] == 0

    # Review errors: foreign/unknown cards, bad ratings, unknown notebooks.
    other = _new_notebook(client, "cards-other")
    foreign_card = client.post(f"/api/notebooks/{other}/flashcards", json={"count": 1})
    assert foreign_card.status_code == 422  # no source yet
    other_source = _add_source(client, other)
    assert other_source["chunk_count"] >= 1
    foreign_card = client.post(f"/api/notebooks/{other}/flashcards", json={"count": 1})
    assert foreign_card.status_code == 201, foreign_card.text
    foreign_card_id = foreign_card.json()["flashcards"][0]["id"]
    cross = client.post(
        f"/api/notebooks/{notebook_id}/flashcards/{foreign_card_id}/review",
        json={"rating": 3},
    )
    assert cross.status_code == 404
    assert cross.json() == {"detail": "Flashcard not found."}
    unknown = client.post(
        f"/api/notebooks/{notebook_id}/flashcards/{uuid4()}/review",
        json={"rating": 3},
    )
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Flashcard not found."}
    malformed = client.post(
        f"/api/notebooks/{notebook_id}/flashcards/not-a-uuid/review",
        json={"rating": 3},
    )
    assert malformed.status_code == 422
    for bad_rating in (0, 5, -1, "good"):
        invalid = client.post(
            f"/api/notebooks/{notebook_id}/flashcards/{first_card}/review",
            json={"rating": bad_rating},
        )
        assert invalid.status_code == 422
    missing_notebook = client.post(
        f"/api/notebooks/00000000-0000-0000-0000-0000000000aa/flashcards/{first_card}/review",
        json={"rating": 3},
    )
    assert missing_notebook.status_code == 404
    assert missing_notebook.json() == {"detail": "Notebook not found."}


# ---------------------------------------------------------------------------
# Generation/grading retries and provider failures
# ---------------------------------------------------------------------------


def test_generation_and_grading_retries_and_failures(client: TestClient) -> None:
    notebook_id = _new_notebook(client, "retry")
    _add_source(client, notebook_id)
    chunk_ids = _notebook_chunk_ids(notebook_id)
    assert chunk_ids
    ungrounded = _quiz_payload([str(uuid4())])
    grounded = _quiz_payload([chunk_ids[0]], title="Recovered quiz")

    # Ungrounded first attempt is rejected; the single retry is grounded.
    scripted = _ScriptedProvider([ungrounded, grounded])
    with _with_provider(scripted) as working:
        response = working.post(f"/api/notebooks/{notebook_id}/quizzes", json={"question_count": 1})
    assert response.status_code == 201, response.text
    quiz = response.json()
    assert scripted.chat_calls == 2
    assert quiz["title"] == "Recovered quiz"
    assert quiz["question_count"] == 1
    assert quiz["rejected_count"] == 0
    assert quiz["usage"] == {
        "prompt_tokens": 22,
        "completion_tokens": 6,
        "total_tokens": 28,
    }
    assert quiz["questions"][0]["evidence_chunk_ids"] == [chunk_ids[0]]
    stored_questions = _rows(
        "SELECT evidence_chunk_ids FROM quiz_questions WHERE quiz_id = %s",
        (quiz["id"],),
    )
    assert [row["evidence_chunk_ids"] for row in stored_questions] == [[chunk_ids[0]]]

    # Always-ungrounded quiz output fails 502 and persists nothing.
    quiz_count_before = len(client.get(f"/api/notebooks/{notebook_id}/quizzes").json()["quizzes"])
    bad_quiz = _ScriptedProvider([ungrounded, ungrounded])
    with _with_provider(bad_quiz) as working:
        failed = working.post(f"/api/notebooks/{notebook_id}/quizzes", json={"question_count": 1})
    assert failed.status_code == 502
    assert failed.json() == {"detail": "The model did not return valid quiz questions."}
    assert bad_quiz.chat_calls == 2
    quiz_count_after = len(client.get(f"/api/notebooks/{notebook_id}/quizzes").json()["quizzes"])
    assert quiz_count_after == quiz_count_before

    # Flashcards: ungrounded first attempt -> retry with grounded card.
    bad_card = _flashcard_payload("Ungrounded front", [str(uuid4())])
    good_card = _flashcard_payload("Grounded front", [chunk_ids[0]])
    scripted_cards = _ScriptedProvider([bad_card, good_card])
    with _with_provider(scripted_cards) as working:
        created_cards = working.post(f"/api/notebooks/{notebook_id}/flashcards", json={"count": 1})
    assert created_cards.status_code == 201, created_cards.text
    cards_body = created_cards.json()
    assert scripted_cards.chat_calls == 2
    assert cards_body["count"] == 1 and cards_body["rejected_count"] == 0
    assert cards_body["flashcards"][0]["front"] == "Grounded front"
    assert cards_body["flashcards"][0]["evidence_chunk_ids"] == [chunk_ids[0]]
    assert cards_body["usage"] == {
        "prompt_tokens": 22,
        "completion_tokens": 6,
        "total_tokens": 28,
    }
    bad_cards = _ScriptedProvider([bad_card, bad_card])
    with _with_provider(bad_cards) as working:
        failed_cards = working.post(f"/api/notebooks/{notebook_id}/flashcards", json={"count": 1})
    assert failed_cards.status_code == 502
    assert failed_cards.json() == {"detail": "The model did not return valid flashcards."}
    assert bad_cards.chat_calls == 2
    assert client.get(f"/api/notebooks/{notebook_id}/flashcards").json()["total_count"] == 1

    # Provider failures surface as 502 without retrying.
    with _with_provider(_FailingProvider()) as failing:
        quiz_failure = failing.post(
            f"/api/notebooks/{notebook_id}/quizzes", json={"question_count": 1}
        )
        cards_failure = failing.post(f"/api/notebooks/{notebook_id}/flashcards", json={"count": 1})
    assert quiz_failure.status_code == 502
    assert quiz_failure.json() == {"detail": "Chat provider failed (HTTP 503)."}
    assert cards_failure.status_code == 502
    assert cards_failure.json() == {"detail": "Chat provider failed (HTTP 503)."}

    # Grading: invalid model payloads retry once; a valid payload on retry wins.
    demo_quiz = _create_quiz(client, notebook_id, question_count=2)
    mcq, short = demo_quiz["questions"]
    short_row = _row(
        "SELECT reference_answer FROM quiz_questions WHERE id = %s",
        (short["id"],),
    )
    assert short_row is not None
    reference_answer = short_row["reference_answer"]
    assert reference_answer
    invalid_grade = json.dumps({"correct": True, "score": 0.25, "feedback": "Inconsistent."})
    valid_grade = json.dumps({"correct": True, "score": 0.8, "feedback": "Good paraphrase."})
    retry_grade = _ScriptedProvider([invalid_grade, valid_grade])
    with _with_provider(retry_grade) as working:
        graded = working.post(
            f"/api/notebooks/{notebook_id}/quizzes/{demo_quiz['id']}/grade",
            json={
                "question_id": short["id"],
                "answer": f"A paraphrase about {reference_answer} in my own words.",
            },
        )
    assert graded.status_code == 200, graded.text
    grade_body = graded.json()
    assert retry_grade.chat_calls == 2
    assert grade_body["graded_by"] == "model"
    assert grade_body["correct"] is True and grade_body["score"] == 0.8
    assert grade_body["feedback"] == "Good paraphrase."
    assert grade_body["model"] == "demo-extractive-v1"
    assert grade_body["usage"] == {
        "prompt_tokens": 22,
        "completion_tokens": 6,
        "total_tokens": 28,
    }
    assert grade_body["reference_answer"] == reference_answer

    # Always-invalid grading payload fails 502 after two attempts, no write.
    attempts_before = _row(
        "SELECT count(*) AS n FROM attempts WHERE notebook_id = %s", (notebook_id,)
    )
    assert attempts_before is not None
    invalid_twice = _ScriptedProvider([invalid_grade, invalid_grade])
    with _with_provider(invalid_twice) as working:
        failed_grade = working.post(
            f"/api/notebooks/{notebook_id}/quizzes/{demo_quiz['id']}/grade",
            json={"question_id": short["id"], "answer": "Another attempt at it."},
        )
    assert failed_grade.status_code == 502
    assert failed_grade.json() == {"detail": "The model did not return a valid grade."}
    assert invalid_twice.chat_calls == 2

    # Provider failure while grading fails 502; validation fails before calling.
    with _with_provider(_FailingProvider()) as failing:
        provider_grade_failure = failing.post(
            f"/api/notebooks/{notebook_id}/quizzes/{demo_quiz['id']}/grade",
            json={"question_id": short["id"], "answer": "Yet another attempt."},
        )
    assert provider_grade_failure.status_code == 502
    assert provider_grade_failure.json() == {"detail": "Chat provider failed (HTTP 503)."}
    with _with_provider(invalid_twice) as working:
        overlong = working.post(
            f"/api/notebooks/{notebook_id}/quizzes/{demo_quiz['id']}/grade",
            json={"question_id": short["id"], "answer": "x" * 2001},
        )
    assert overlong.status_code == 422
    assert invalid_twice.chat_calls == 2
    attempts_after = _row(
        "SELECT count(*) AS n FROM attempts WHERE notebook_id = %s", (notebook_id,)
    )
    assert attempts_after is not None and attempts_after["n"] == attempts_before["n"] == 1

    # Deterministic paths (exact short answer, MCQ) never call the provider.
    unused = _ScriptedProvider(["this reply must never be used"])
    with _with_provider(unused) as working:
        exact_response = working.post(
            f"/api/notebooks/{notebook_id}/quizzes/{demo_quiz['id']}/grade",
            json={"question_id": short["id"], "answer": reference_answer},
        )
        mcq_row = _row(
            "SELECT correct_option FROM quiz_questions WHERE id = %s",
            (mcq["id"],),
        )
        assert mcq_row is not None
        mcq_answer = mcq["options"][int(mcq_row["correct_option"])]
        mcq_response = working.post(
            f"/api/notebooks/{notebook_id}/quizzes/{demo_quiz['id']}/grade",
            json={"question_id": mcq["id"], "answer": mcq_answer},
        )
    assert exact_response.status_code == 200
    exact_body = exact_response.json()
    assert exact_body["graded_by"] == "exact" and exact_body["correct"] is True
    assert exact_body["score"] == 1.0 and exact_body["usage"] == {}
    assert mcq_response.status_code == 200
    mcq_body = mcq_response.json()
    assert mcq_body["graded_by"] == "mcq" and mcq_body["correct"] is True
    assert mcq_body["score"] == 1.0 and mcq_body["usage"] == {}
    assert unused.chat_calls == 0


# ---------------------------------------------------------------------------
# Notes, resolved citations, redaction, and source reading
# ---------------------------------------------------------------------------


def test_notes_citations_and_redaction(client: TestClient) -> None:
    notebook_id = _new_notebook(client, "notes")
    first_source = _add_source(client, notebook_id, title="Photosynthesis notes", content=NOTE)
    second_source = _add_source(client, notebook_id, title="Respiration notes", content=SECOND_NOTE)
    first_chunk = _source_chunk_ids(first_source["id"])[0]
    second_chunk = _source_chunk_ids(second_source["id"])[0]

    created = client.post(
        f"/api/notebooks/{notebook_id}/notes",
        json={
            "text": "Remember chlorophyll absorbs light.",
            "evidence_chunk_ids": [second_chunk, first_chunk],
        },
    )
    assert created.status_code == 201, created.text
    note = created.json()
    assert set(note) == NOTE_KEYS
    assert note["notebook_id"] == notebook_id
    assert note["content"] == "Remember chlorophyll absorbs light."
    assert note["evidence_chunk_ids"] == [second_chunk, first_chunk]
    assert note["created_by"] == "learner" and note["run_id"] is None
    citations = note["citations"]
    assert [citation["chunk_id"] for citation in citations] == [second_chunk, first_chunk]
    for citation in citations:
        assert set(citation) == CITATION_KEYS
        assert citation["source_id"] in {first_source["id"], second_source["id"]}
    first_citation = citations[1]
    assert first_citation["chunk_id"] == first_chunk
    assert first_citation["source_id"] == first_source["id"]
    assert first_citation["source_title"] == "Photosynthesis notes"
    assert first_citation["heading"] == ""
    assert first_citation["ordinal"] == 0
    assert "chlorophyll" in first_citation["snippet"].lower()
    second_citation = citations[0]
    assert second_citation["chunk_id"] == second_chunk
    assert second_citation["source_id"] == second_source["id"]
    assert second_citation["source_title"] == "Respiration notes"
    assert second_citation["heading"] == "Respiration"
    assert second_citation["ordinal"] == 0
    assert "respiration" in second_citation["snippet"].lower()

    # Second note without evidence has empty citations; list is newest first.
    second_note_response = client.post(
        f"/api/notebooks/{notebook_id}/notes",
        json={"text": "Review before the quiz."},
    )
    assert second_note_response.status_code == 201, second_note_response.text
    second_note = second_note_response.json()
    assert second_note["evidence_chunk_ids"] == []
    assert second_note["citations"] == []
    listed = client.get(f"/api/notebooks/{notebook_id}/notes")
    assert listed.status_code == 200
    listed_notes = listed.json()["notes"]
    assert len(listed_notes) == 2 and len({item["id"] for item in listed_notes}) == 2
    db_order = _rows(
        "SELECT id::text AS id FROM notes WHERE notebook_id = %s ORDER BY created_at DESC, id DESC",
        (notebook_id,),
    )
    assert [item["id"] for item in listed_notes] == [row["id"] for row in db_order]
    assert {item["id"] for item in listed_notes} == {note["id"], second_note["id"]}
    for item in listed_notes:
        assert set(item) == NOTE_KEYS
        assert item["notebook_id"] == notebook_id

    # Evidence must resolve in this notebook; others 422 and write nothing.
    other = _new_notebook(client, "notes-other")
    other_source = _add_source(client, other, title="Other notes", content=NOTE)
    other_chunk = _source_chunk_ids(other_source["id"])[0]
    for evidence in ([other_chunk], [str(uuid4())]):
        rejected = client.post(
            f"/api/notebooks/{notebook_id}/notes",
            json={"text": "Should not persist.", "evidence_chunk_ids": evidence},
        )
        assert rejected.status_code == 422
        assert rejected.json() == {
            "detail": "Note evidence must reference chunks in this notebook."
        }
    assert client.get(f"/api/notebooks/{other}/notes").json() == {"notes": []}
    unknown_notebook = client.post(
        "/api/notebooks/00000000-0000-0000-0000-0000000000aa/notes",
        json={"text": "Nope."},
    )
    assert unknown_notebook.status_code == 404
    assert unknown_notebook.json() == {"detail": "Notebook not found."}
    assert client.get("/api/notebooks/00000000-0000-0000-0000-0000000000aa/notes").json() == {
        "detail": "Notebook not found."
    }

    note_count = _row("SELECT count(*) AS n FROM notes WHERE notebook_id = %s", (notebook_id,))
    assert note_count is not None and note_count["n"] == 2

    # Configuring secrets redacts learner note content before storage and in responses.
    llm_secret = "sk-itest-m2-llm-1234567890"
    embed_secret = "sk-itest-m2-embed-0987654321"
    extra_term = "itest-m2-private-term"
    with _with_settings(
        llm_api_key=llm_secret,
        embedding_api_key=embed_secret,
        secret_redaction_terms=f"alpha, {extra_term}",
    ) as redacting:
        redacted_response = redacting.post(
            f"/api/notebooks/{notebook_id}/notes",
            json={
                "text": (
                    f"Provider key {llm_secret} and embedding key {embed_secret} "
                    f"and {extra_term} must never be stored."
                )
            },
        )
        assert redacted_response.status_code == 201, redacted_response.text
        redacted = redacted_response.json()
        listed_redacted = redacting.get(f"/api/notebooks/{notebook_id}/notes")
    assert redacted["content"] == (
        "Provider key [redacted] and embedding key [redacted] and [redacted] must never be stored."
    )
    for secret in (llm_secret, embed_secret, extra_term):
        assert secret not in redacted["content"]
        assert secret not in listed_redacted.text
    stored_note = _row("SELECT content FROM notes WHERE id = %s", (redacted["id"],))
    assert stored_note is not None
    assert stored_note["content"] == redacted["content"]


def test_sources_read_pagination_and_scoping(client: TestClient) -> None:
    notebook_id = _new_notebook(client, "sources")
    source = _add_source(client, notebook_id, title="Long notes", content=LONG_NOTE)
    assert source["chunk_count"] >= 3
    chunk_rows = _rows(
        "SELECT id::text AS id, ordinal, heading, text FROM chunks "
        "WHERE notebook_id = %s ORDER BY ordinal, id",
        (notebook_id,),
    )
    assert len(chunk_rows) == source["chunk_count"]

    listed = client.get(f"/api/notebooks/{notebook_id}/sources")
    assert listed.status_code == 200
    assert set(listed.json()) == {"sources"}
    summaries = listed.json()["sources"]
    assert len(summaries) == 1
    summary = summaries[0]
    assert set(summary) == SOURCE_LIST_KEYS
    assert summary["source_id"] == source["id"]
    assert summary["title"] == "Long notes"
    assert summary["kind"] == "md"
    assert summary["status"] == "ready"
    assert summary["chunk_count"] == source["chunk_count"]

    # Read every chunk through the public endpoint two at a time.
    collected: list[dict[str, Any]] = []
    after: int | None = None
    pages = 0
    while True:
        params: dict[str, int] = {"limit": 2}
        if after is not None:
            params["after_ordinal"] = after
        page = client.get(f"/api/notebooks/{notebook_id}/sources/{source['id']}", params=params)
        assert page.status_code == 200, page.text
        payload = page.json()
        assert set(payload) == {"source", "items", "next_ordinal"}
        assert payload["source"] == {
            "source_id": source["id"],
            "title": "Long notes",
            "kind": "md",
            "status": "ready",
        }
        assert len(payload["items"]) <= 2
        for item in payload["items"]:
            assert set(item) == SOURCE_ITEM_KEYS
            assert item["source_id"] == source["id"]
            assert item["chunk_id"]
        collected.extend(payload["items"])
        pages += 1
        after = payload["next_ordinal"]
        if after is None:
            break
    assert pages >= 2
    assert [item["ordinal"] for item in collected] == [row["ordinal"] for row in chunk_rows]
    assert [item["chunk_id"] for item in collected] == [row["id"] for row in chunk_rows]
    assert [item["text"] for item in collected] == [row["text"] for row in chunk_rows]
    assert [item["heading"] for item in collected] == [row["heading"] or "" for row in chunk_rows]

    # A cursor past the end yields an empty page, not an error.
    end = client.get(
        f"/api/notebooks/{notebook_id}/sources/{source['id']}",
        params={"after_ordinal": 999},
    )
    assert end.status_code == 200
    assert end.json()["items"] == [] and end.json()["next_ordinal"] is None

    # Notebook scoping and 404s.
    other = _new_notebook(client, "sources-other")
    other_source = _add_source(client, other, title="Other notes", content=NOTE)
    other_listing = client.get(f"/api/notebooks/{other}/sources").json()["sources"]
    assert [item["source_id"] for item in other_listing] == [other_source["id"]]
    cross = client.get(f"/api/notebooks/{notebook_id}/sources/{other_source['id']}")
    assert cross.status_code == 404
    assert cross.json() == {"detail": "Source not found."}
    unknown = client.get(f"/api/notebooks/{notebook_id}/sources/{uuid4()}")
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Source not found."}
    missing_notebook = client.get("/api/notebooks/00000000-0000-0000-0000-0000000000aa/sources")
    assert missing_notebook.status_code == 404
    assert missing_notebook.json() == {"detail": "Notebook not found."}
    assert (
        client.get(
            f"/api/notebooks/{notebook_id}/sources/{source['id']}", params={"limit": 0}
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/notebooks/{notebook_id}/sources/{source['id']}",
            params={"after_ordinal": -1},
        ).status_code
        == 422
    )


# ---------------------------------------------------------------------------
# Agent HTTP routes (smoke; harness behaviour is covered by tests/agent)
# ---------------------------------------------------------------------------


def test_agent_routes_smoke(client: TestClient) -> None:
    notebook_id = _new_notebook(client, "agent")
    _add_source(client, notebook_id)

    response = client.post(
        f"/api/notebooks/{notebook_id}/agent/chat",
        json={"message": AGENT_QUESTION},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == CHAT_KEYS
    assert body["status"] == "completed"
    assert body["result_kind"] == "grounded_answer"
    run = body["run"]
    assert set(run) == RUN_SUMMARY_KEYS
    assert run["id"] == body["run_id"]
    assert run["notebook_id"] == notebook_id
    assert run["conversation_id"] == body["conversation_id"]
    assert run["status"] == "completed" and run["result_kind"] == "grounded_answer"
    assert run["prompt_version"] == "m2-agent-v1"
    assert run["model"]
    assert run["error_code"] is None and run["cost_usd"] is None
    assert run["step_count"] >= 2 and run["tool_call_count"] >= 1
    assert run["input_tokens"] > 0 and run["output_tokens"] > 0
    assert run["latency_ms"] >= 0
    assert run["finished_at"] >= run["started_at"]

    user_message = body["user_message"]
    assert user_message["role"] == "user"
    assert user_message["content"] == AGENT_QUESTION
    assert user_message["kind"] is None
    assert user_message["agent_run_id"] == body["run_id"]
    assistant_message = body["assistant_message"]
    assert assistant_message["role"] == "assistant"
    assert assistant_message["kind"] == "grounded_answer"
    assert assistant_message["agent_run_id"] == body["run_id"]
    assert assistant_message["insufficient_evidence"] is False
    assert "chlorophyll" in assistant_message["content"].lower()
    assert assistant_message["citations"]

    # Run list and run detail endpoints.
    runs = client.get(f"/api/notebooks/{notebook_id}/agent/runs")
    assert runs.status_code == 200
    runs_body = runs.json()
    assert set(runs_body) == {"runs"}
    assert len(runs_body["runs"]) == 1
    summary = runs_body["runs"][0]
    assert set(summary) == RUN_SUMMARY_KEYS
    assert summary["id"] == body["run_id"]
    detail = client.get(f"/api/notebooks/{notebook_id}/agent/runs/{body['run_id']}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert set(detail_body) == {"run", "steps", "tool_calls"}
    assert set(detail_body["run"]) == RUN_SUMMARY_KEYS | {"error_message"}
    assert detail_body["run"]["id"] == body["run_id"]
    assert detail_body["run"]["error_message"] is None
    assert detail_body["steps"]
    assert detail_body["steps"][-1]["kind"] == "final"
    assert detail_body["tool_calls"]

    # Continuation in the same conversation stores both runs' messages with
    # agent_run_id and kind, and the M1 conversation view returns them.
    follow_up = client.post(
        f"/api/notebooks/{notebook_id}/agent/chat",
        json={
            "message": AGENT_QUESTION,
            "conversation_id": body["conversation_id"],
        },
    )
    assert follow_up.status_code == 200, follow_up.text
    second = follow_up.json()
    assert set(second) == CHAT_KEYS
    assert second["conversation_id"] == body["conversation_id"]
    assert second["run_id"] != body["run_id"]
    conversation = client.get(f"/api/conversations/{body['conversation_id']}")
    assert conversation.status_code == 200
    messages = conversation.json()["messages"]
    assert [message["role"] for message in messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert [message["kind"] for message in messages] == [
        None,
        "grounded_answer",
        None,
        "grounded_answer",
    ]
    assert [message["agent_run_id"] for message in messages] == [
        body["run_id"],
        body["run_id"],
        second["run_id"],
        second["run_id"],
    ]
    assert messages[0]["content"] == AGENT_QUESTION
    assert len(client.get(f"/api/notebooks/{notebook_id}/agent/runs").json()["runs"]) == 2

    # Run traces are notebook-scoped; malformed ids are 404s, not 500s.
    other = _new_notebook(client, "agent-other")
    cross_run = client.get(f"/api/notebooks/{other}/agent/runs/{body['run_id']}")
    assert cross_run.status_code == 404
    assert cross_run.json() == {"detail": "Run not found."}
    malformed_run = client.get(f"/api/notebooks/{notebook_id}/agent/runs/not-a-uuid")
    assert malformed_run.status_code == 404
    assert malformed_run.json() == {"detail": "Run not found."}
    missing_notebook = client.get("/api/notebooks/00000000-0000-0000-0000-0000000000aa/agent/runs")
    assert missing_notebook.status_code == 404
    assert missing_notebook.json() == {"detail": "Notebook not found."}
    assert (
        client.get(f"/api/notebooks/{notebook_id}/agent/runs", params={"limit": 0}).status_code
        == 422
    )

    # Route-level message cap and schema validation.
    with _with_settings(agent_max_message_chars=10) as capped:
        too_long = capped.post(
            f"/api/notebooks/{notebook_id}/agent/chat",
            json={"message": "x" * 11},
        )
    assert too_long.status_code == 422
    assert too_long.json() == {"detail": "Message exceeds the 10 character limit."}
    empty = client.post(f"/api/notebooks/{notebook_id}/agent/chat", json={"message": ""})
    assert empty.status_code == 422
    assert (
        client.post(
            "/api/notebooks/00000000-0000-0000-0000-0000000000aa/agent/chat",
            json={"message": AGENT_QUESTION},
        ).status_code
        == 404
    )
