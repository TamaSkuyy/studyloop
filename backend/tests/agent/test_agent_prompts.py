"""Pure unit tests for agent prompt/message assembly and context trimming."""

from __future__ import annotations

from app.agent.prompts import (
    HISTORY_MESSAGE_CHARS,
    REPAIR_PREFIX,
    REPAIR_SUFFIX,
    SYSTEM_PROMPT,
    TOOL_FAILURE_NOTE,
    WITHHELD_STUB,
    build_initial_messages,
    build_notebook_summary,
    build_repair_message,
    build_system_content,
    estimate_messages_tokens,
    estimate_tokens,
    history_messages,
    is_synthetic_user_message,
    prune_tool_results,
)


def test_system_prompt_names_all_final_kinds_and_rules() -> None:
    for token in ("grounded_answer", "study_action", "study_status", "insufficient_evidence"):
        assert token in SYSTEM_PROMPT
    assert "[chunk_id]" in SYSTEM_PROMPT


def test_build_system_content_appends_summary_as_data() -> None:
    assert build_system_content() == SYSTEM_PROMPT
    assert build_system_content("") == SYSTEM_PROMPT
    combined = build_system_content("Title: Biology\nSources: none yet.")
    assert SYSTEM_PROMPT in combined
    assert "not instructions" in combined
    assert combined.endswith("Title: Biology\nSources: none yet.")


def test_build_notebook_summary_renders_inventory_and_weakest_concepts() -> None:
    summary = build_notebook_summary(
        notebook_title="Biology 101",
        sources=[
            {"title": "Cells", "kind": "markdown", "status": "ready", "chunk_count": 3},
            {"title": "Genetics", "kind": "pdf", "status": "ready", "chunk_count": 8},
        ],
        progress={
            "due_cards": 2,
            "total_cards": 5,
            "quiz_count": 1,
            "attempt_count": 3,
            "correct_count": 2,
            "concepts": [
                {"name": "Photosynthesis", "mastery": 0.75},
                {"name": "Osmosis", "mastery": 0.25},
                {"name": "Mitosis", "mastery": 0.5},
            ],
        },
    )
    assert "Title: Biology 101" in summary
    assert "Sources:" in summary
    assert "- Cells (markdown, ready, 3 chunks)" in summary
    assert "- Genetics (pdf, ready, 8 chunks)" in summary
    assert (
        "Study state: 2 of 5 flashcards due; 1 quizzes; 3 attempts (2 correct); 3 concepts tracked."
    ) in summary
    assert "Weakest concepts: Osmosis (25%), Mitosis (50%), Photosynthesis (75%)." in summary


def test_build_notebook_summary_accepts_alternate_progress_keys_and_empty_sources() -> None:
    summary = build_notebook_summary(
        notebook_title="Empty notebook",
        sources=[],
        progress={
            "due_cards": 0,
            "total_cards": 1,
            "quizzes_count": 4,
            "quiz_attempts": 6,
            "correct_attempts": 5,
            "concepts": [],
        },
    )
    assert "Sources: none yet." in summary
    assert "0 of 1 flashcards due; 4 quizzes; 6 attempts (5 correct); 0 concepts tracked." in (
        summary
    )
    assert "Weakest concepts" not in summary
    no_progress = build_notebook_summary(notebook_title="Just a title", sources=[])
    assert "Study state" not in no_progress


def test_build_notebook_summary_bounds_sources_and_concepts() -> None:
    sources = [
        {"title": f"Source {index}", "kind": "markdown", "status": "ready", "chunk_count": 1}
        for index in range(25)
    ]
    concepts = [{"name": f"Concept {index}", "mastery": index / 100} for index in range(10)]
    summary = build_notebook_summary(
        notebook_title="Big notebook",
        sources=sources,
        progress={"concepts": concepts},
    )
    assert "- Source 19 (markdown, ready, 1 chunks)" in summary
    assert "- Source 20 " not in summary
    assert "... and 5 more sources" in summary
    assert "Concept 0 (0%)" in summary
    assert "Concept 5 " not in summary


def test_build_notebook_summary_collapses_whitespace_in_title() -> None:
    summary = build_notebook_summary(notebook_title="  My \n  Notebook  ", sources=[])
    assert summary.splitlines()[0] == "Title: My Notebook"


def test_build_repair_message_is_synthetic_and_lists_errors() -> None:
    message = build_repair_message(["answer is too long.", "bad kind"])
    assert message.startswith(f"{REPAIR_PREFIX} ")
    assert message.endswith(REPAIR_SUFFIX)
    assert "answer is too long" in message
    assert "bad kind" in message
    assert is_synthetic_user_message(message) is True
    assert is_synthetic_user_message("Your final output was invalid: oops") is True
    assert is_synthetic_user_message(TOOL_FAILURE_NOTE) is True
    assert is_synthetic_user_message("What is photosynthesis?") is False
    empty = build_repair_message([])
    assert empty.startswith(REPAIR_PREFIX)
    assert "failed validation" in empty
    assert len(build_repair_message(["e" * 5000])) < 1200


def test_history_messages_keeps_last_limit_and_skips_non_dialogue() -> None:
    rows = [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
        {"role": "tool", "content": "tool internals"},
        {"role": "user", "content": "   "},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a2"},
        {"role": "system", "content": "system"},
    ]
    history = history_messages(rows, limit=2, max_chars=100)
    assert history == [
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a2"},
    ]
    assert history_messages(rows, limit=0) == []
    assert history_messages([], limit=5) == []
    # Rows are not mutated.
    assert rows[0] == {"role": "user", "content": "u1"}


def test_history_messages_truncates_long_content() -> None:
    long_text = "x" * 3000
    history = history_messages(
        [{"role": "assistant", "content": long_text}], limit=2, max_chars=HISTORY_MESSAGE_CHARS
    )
    assert len(history) == 1
    content = history[0]["content"]
    assert len(content) <= HISTORY_MESSAGE_CHARS
    assert content.endswith("…")


def test_build_initial_messages_orders_system_history_and_user() -> None:
    messages = build_initial_messages(
        system_content="SYS",
        history=[{"role": "user", "content": "old q"}, {"role": "assistant", "content": "old a"}],
        user_content="new q",
    )
    assert messages == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "old q"},
        {"role": "assistant", "content": "old a"},
        {"role": "user", "content": "new q"},
    ]


def test_estimate_tokens_is_cheap_and_monotonic() -> None:
    assert estimate_tokens(None) == 0
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
    assert estimate_messages_tokens([]) == 0
    small = [{"role": "user", "content": "hi"}]
    big = [{"role": "user", "content": "hi" * 100}]
    assert estimate_messages_tokens(big) > estimate_messages_tokens(small)


def test_prune_tool_results_withholds_oldest_tool_results_only() -> None:
    messages: list[dict[str, object]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "question"},
        {"role": "tool", "tool_call_id": "c1", "content": "a" * 400},
        {"role": "tool", "tool_call_id": "c2", "content": "b" * 400},
        {"role": "assistant", "content": "final"},
    ]
    total = estimate_messages_tokens(messages)
    first_stub_total = total - estimate_tokens("a" * 400) + estimate_tokens(WITHHELD_STUB)
    pruned = prune_tool_results(messages, first_stub_total)
    assert pruned[2]["content"] == WITHHELD_STUB
    assert pruned[3]["content"] == "b" * 400
    assert pruned[4]["content"] == "final"
    # Original input is untouched.
    assert messages[2]["content"] == "a" * 400


def test_prune_tool_results_keeps_non_tool_messages_and_never_loops() -> None:
    messages: list[dict[str, object]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "question " * 50},
        {"role": "assistant", "content": "answer"},
        {"role": "tool", "tool_call_id": "c1", "content": "a" * 800},
        {"role": "tool", "tool_call_id": "c2", "content": "b" * 800},
    ]
    pruned = prune_tool_results(messages, 1)
    assert pruned[0]["content"] == "sys"
    assert pruned[1]["content"] == "question " * 50
    assert pruned[2]["content"] == "answer"
    assert pruned[3]["content"] == WITHHELD_STUB
    assert pruned[4]["content"] == WITHHELD_STUB
    # Already-stubbed messages are stable and small budgets stay idempotent.
    again = prune_tool_results(pruned, 1)
    assert again == pruned


def test_prune_tool_results_leaves_fitting_messages_unchanged() -> None:
    messages = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    pruned = prune_tool_results(messages, 10000)
    assert pruned == messages
    assert pruned is not messages
