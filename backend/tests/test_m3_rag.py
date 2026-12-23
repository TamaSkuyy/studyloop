"""M3 RAG unit tests: opt-in fixed chunking and hybrid+rerank retrieval helpers."""

from __future__ import annotations

import pytest
from evals.scoring import tokenize

from app.rag.chunking import (
    CHUNKER_VERSION,
    FIXED_MAX_CHUNK_CHARS,
    FIXED_OVERLAP_CHARS,
    ChunkerConfig,
    chunk_document,
    chunk_with_config,
    default_chunker_config,
)
from app.rag.retrieval import (
    RERANK_WEIGHT,
    VALID_MODES,
    RetrievalConfig,
    fuse_rankings,
    lexical_overlap,
    rerank_by_lexical_overlap,
)

# ---------------------------------------------------------------------------
# Chunking: defaults unchanged, fixed strategy opt-in only
# ---------------------------------------------------------------------------


def _markdown_doc() -> str:
    return (
        "# Guide\n\n"
        "Intro paragraph that belongs to the guide heading.\n\n"
        "## Interleaving\n\n"
        "Interleaving mixes different problem types in one session. "
        "It improves discrimination between related concepts. "
        + "Interleaving also helps learners choose the right strategy instead of guessing. "
        * 5
        + "\n\n"
        "```python\n"
        "# Not a real heading\n"
        "x = 1\n"
        "```\n\n"
        "## Spacing\n\n"
        "Spacing repeats a concept over increasing intervals.\n"
    )


def test_default_chunking_is_identical_to_explicit_structure_strategy() -> None:
    text = _markdown_doc()
    default_chunks = chunk_document(text)
    explicit = chunk_document(text, strategy="structure", max_chars=3000, overlap_chars=200)
    assert default_chunks == explicit
    assert [chunk.heading for chunk in default_chunks] == [
        "Guide",
        "Guide > Interleaving",
        "Guide > Spacing",
    ]
    assert default_chunks[0].text.startswith("Guide\n\n")
    assert CHUNKER_VERSION == "markdown-char-v1"


def test_chunker_config_defaults_preserve_structure_version() -> None:
    config = ChunkerConfig()
    assert config.strategy == "structure"
    assert (config.max_chars, config.overlap_chars) == (3000, 200)
    assert config.version == CHUNKER_VERSION
    assert config.as_dict() == {
        "strategy": "structure",
        "max_chars": 3000,
        "overlap_chars": 200,
        "version": CHUNKER_VERSION,
    }
    fixed = default_chunker_config("fixed")
    assert fixed.strategy == "fixed"
    assert (fixed.max_chars, fixed.overlap_chars) == (FIXED_MAX_CHUNK_CHARS, FIXED_OVERLAP_CHARS)
    assert (FIXED_MAX_CHUNK_CHARS, FIXED_OVERLAP_CHARS) == (1200, 200)
    assert fixed.version == "fixed-char-1200-200"
    assert default_chunker_config("structure") == ChunkerConfig()
    other = ChunkerConfig(strategy="fixed", max_chars=800, overlap_chars=50)
    assert other.version == "fixed-char-800-50"


def test_fixed_strategy_ignores_headings_and_respects_window_size() -> None:
    text = _markdown_doc()
    fixed = chunk_document(text, strategy="fixed", max_chars=500, overlap_chars=50)
    assert len(fixed) >= 2
    assert all(chunk.heading is None for chunk in fixed)
    assert all(len(chunk.text) <= 500 for chunk in fixed)
    assert [chunk.ordinal for chunk in fixed] == list(range(len(fixed)))
    # The markdown heading text is kept as plain text inside the windows.
    assert any("# Guide" in chunk.text for chunk in fixed)
    assert any("# Not a real heading" in chunk.text for chunk in fixed)
    # Unlike structure chunking, sections are not separated into heading chunks.
    structured = chunk_document(text, strategy="structure", max_chars=500, overlap_chars=50)
    assert any(chunk.heading == "Guide > Interleaving" for chunk in structured)
    assert all(chunk.heading is None for chunk in fixed)


def test_fixed_strategy_overlaps_adjacent_windows() -> None:
    words = " ".join(f"concept{index}" for index in range(900))
    chunks = chunk_document(words, strategy="fixed", max_chars=1000, overlap_chars=200)
    assert len(chunks) >= 3
    assert all(len(chunk.text) <= 1000 for chunk in chunks)
    assert chunks[0].text[-100:] in chunks[1].text
    assert chunks[1].text[-100:] in chunks[2].text
    # The whole document is covered: every word appears in at least one window.
    joined = " ".join(chunk.text for chunk in chunks)
    assert "concept0 " in joined and "concept899" in joined


def test_fixed_strategy_handles_long_unbroken_text_and_zero_overlap() -> None:
    text = "a" * 2500
    chunks = chunk_document(text, strategy="fixed", max_chars=1000, overlap_chars=100)
    # The final window starts at 1800, so it carries the 100-char overlap too.
    assert [len(chunk.text) for chunk in chunks] == [1000, 1000, 700]
    without_overlap = chunk_document("b" * 2500, strategy="fixed", max_chars=1000, overlap_chars=0)
    assert [len(chunk.text) for chunk in without_overlap] == [1000, 1000, 500]
    assert "".join(chunk.text for chunk in without_overlap) == "b" * 2500


def test_fixed_strategy_short_and_blank_documents() -> None:
    assert chunk_document("   \n\n\t ", strategy="fixed") == []
    single = chunk_document("  short doc  ", strategy="fixed")
    assert len(single) == 1
    assert single[0].text == "short doc"
    assert single[0].heading is None


def test_chunk_with_config_matches_direct_chunk_document() -> None:
    text = _markdown_doc()
    for config in (
        ChunkerConfig(),
        default_chunker_config("fixed"),
        ChunkerConfig(strategy="fixed", max_chars=700, overlap_chars=100),
        ChunkerConfig(strategy="structure", max_chars=500, overlap_chars=80),
    ):
        assert chunk_with_config(text, config) == chunk_document(
            text,
            strategy=config.strategy,
            max_chars=config.max_chars,
            overlap_chars=config.overlap_chars,
        )


def test_chunker_validation_rejects_bad_strategies_and_sizes() -> None:
    with pytest.raises(ValueError):
        chunk_document("hello", strategy="sentence")
    with pytest.raises(ValueError):
        ChunkerConfig(strategy="sliding").validate()
    with pytest.raises(ValueError):
        ChunkerConfig(max_chars=499).validate()
    with pytest.raises(ValueError):
        ChunkerConfig(max_chars=True).validate()  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ChunkerConfig(overlap_chars=-1).validate()
    with pytest.raises(ValueError):
        ChunkerConfig(overlap_chars=3000).validate()
    with pytest.raises(ValueError):
        chunk_document("hello", strategy="fixed", max_chars=500, overlap_chars=-1)
    with pytest.raises(ValueError):
        chunk_document("hello", strategy="fixed", max_chars=500, overlap_chars=500)
    # Structure path keeps its original minimum-size error.
    with pytest.raises(ValueError, match="max_chars must be at least 500"):
        chunk_document("hello", max_chars=499, strategy="structure")


# ---------------------------------------------------------------------------
# Retrieval: hybrid_rerank config + deterministic lexical-overlap rerank
# ---------------------------------------------------------------------------


def test_hybrid_rerank_mode_is_valid_and_uses_both_legs() -> None:
    assert "hybrid_rerank" in VALID_MODES
    config = RetrievalConfig(mode="hybrid_rerank").validate()
    assert config.as_dict() == {
        "mode": "hybrid_rerank",
        "vector_k": 10,
        "lexical_k": 10,
        "rrf_k": 60,
        "evidence_k": 6,
    }
    assert config.uses_vector is True
    assert config.uses_lexical is True
    # Existing modes keep their leg selection.
    assert RetrievalConfig(mode="hybrid").uses_vector is True
    assert RetrievalConfig(mode="hybrid").uses_lexical is True
    assert RetrievalConfig(mode="vector").uses_vector is True
    assert RetrievalConfig(mode="vector").uses_lexical is False
    assert RetrievalConfig(mode="lexical").uses_vector is False
    assert RetrievalConfig(mode="lexical").uses_lexical is True


def test_hybrid_rerank_rejects_bad_mode_and_sizes() -> None:
    with pytest.raises(ValueError):
        RetrievalConfig(mode="rerank").validate()  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        RetrievalConfig(mode="hybrid_rerank", evidence_k=0).validate()
    with pytest.raises(ValueError):
        RetrievalConfig(mode="hybrid_rerank", vector_k=51).validate()


def test_lexical_overlap_is_fraction_of_query_content_terms() -> None:
    assert lexical_overlap("alpha beta", "alpha gamma") == 0.5
    assert lexical_overlap("alpha beta", "alpha beta gamma") == 1.0
    assert lexical_overlap("alpha beta", "gamma delta") == 0.0
    # Stopwords and duplicate query terms do not change the denominator.
    assert lexical_overlap("the alpha alpha", "alpha beta") == 1.0
    # Empty / stopword-only queries and empty text score zero.
    assert lexical_overlap("", "alpha beta") == 0.0
    assert lexical_overlap("the of and", "the of and") == 0.0
    assert lexical_overlap("alpha", "") == 0.0
    # Light plural folding and numeric-comma normalization mirror scoring.
    assert lexical_overlap("chunks", "one chunk") == 1.0
    assert lexical_overlap("1,5 chunks", "limit 1.5 chunk") == 1.0


def test_lexical_overlap_matches_eval_scoring_tokenizer() -> None:
    query = "How do I set up spaced repetition for 1,000 flashcards?"
    text = "Spaced repetition uses intervals. Review 1000 flashcard items on a schedule."
    query_terms = set(tokenize(query))
    text_terms = set(tokenize(text))
    expected = len(query_terms & text_terms) / len(query_terms)
    assert lexical_overlap(query, text) == pytest.approx(expected)
    # A query whose terms are all covered scores 1.0 (plural folding applies).
    assert (
        lexical_overlap("spaced repetition flashcards", "Spaced repetition flashcard items") == 1.0
    )


def test_rerank_adds_weighted_overlap_and_keeps_ranks() -> None:
    candidates = [
        ("chunk-a", 0.032, 1, 2),
        ("chunk-b", 0.031, 2, 1),
        ("chunk-c", 0.030, 3, 3),
    ]
    texts = {
        "chunk-a": "interleaving mixes problem types",
        "chunk-b": "unrelated material about pottery",
        "chunk-c": "spacing repeats concepts over intervals",
    }
    reranked = rerank_by_lexical_overlap("interleaving problem types", candidates, texts, limit=10)
    by_id = {row[0]: row for row in reranked}
    assert by_id["chunk-a"][1] == pytest.approx(0.032 + RERANK_WEIGHT * 1.0)
    assert by_id["chunk-b"][1] == pytest.approx(0.031)
    assert by_id["chunk-c"][1] == pytest.approx(0.030)
    assert [row[0] for row in reranked] == ["chunk-a", "chunk-b", "chunk-c"]
    # vector_rank / lexical_rank pass through unchanged.
    assert by_id["chunk-a"][2:] == (1, 2)
    assert by_id["chunk-b"][2:] == (2, 1)
    # Input order is not mutated.
    assert [row[0] for row in candidates] == ["chunk-a", "chunk-b", "chunk-c"]


def test_rerank_overlap_can_promote_and_ties_break_on_chunk_id() -> None:
    candidates = [
        ("chunk-b", 0.030, 1, None),
        ("chunk-a", 0.030, None, 1),
        ("chunk-c", 0.030, 2, 2),
    ]
    texts = {"chunk-a": "alpha", "chunk-b": "beta", "chunk-c": "alpha beta"}
    reranked = rerank_by_lexical_overlap("alpha beta", candidates, texts, limit=2)
    # chunk-c gets the full 0.02 bonus (0.05), chunk-a/chunk-b tie at 0.04 and
    # sort by chunk id; chunk-c first, chunk-a second, limit drops chunk-b.
    assert [row[0] for row in reranked] == ["chunk-c", "chunk-a"]
    assert reranked[0][1] == pytest.approx(0.030 + 0.02 * 1.0)
    assert reranked[1][1] == pytest.approx(0.030 + 0.02 * 0.5)


def test_rerank_missing_text_and_custom_weight_and_limit_guard() -> None:
    candidates = [("chunk-a", 0.02, 1, 1), ("chunk-b", 0.02, 2, 2)]
    texts = {"chunk-b": "alpha beta"}
    reranked = rerank_by_lexical_overlap("alpha", candidates, texts, limit=10, weight=0.5)
    by_id = {row[0]: row for row in reranked}
    assert by_id["chunk-a"][1] == pytest.approx(0.02)
    assert by_id["chunk-b"][1] == pytest.approx(0.02 + 0.5 * 1.0)
    assert [row[0] for row in reranked] == ["chunk-b", "chunk-a"]
    assert rerank_by_lexical_overlap("alpha", candidates, texts, limit=10, weight=0.0)[0][1] == (
        pytest.approx(0.02)
    )
    with pytest.raises(ValueError):
        rerank_by_lexical_overlap("alpha", candidates, texts, limit=0)


def test_rerank_is_deterministic_and_preserves_fused_ranks() -> None:
    fused = fuse_rankings(["v1", "v2", "v3"], ["l1", "l2", "v2"], rrf_k=60, limit=10)
    texts = {
        "v2": "shared topic about interleaving",
        "l1": "shared topic about spacing",
        "v1": "something else",
        "v3": "interleaving problem types",
        "l2": "interleaving problem types",
    }
    query = "interleaving problem types"
    first = rerank_by_lexical_overlap(query, fused, texts, limit=5)
    second = rerank_by_lexical_overlap(query, fused, texts, limit=5)
    assert first == second
    assert {row[0] for row in first} == {row[0] for row in fused}
    # Every original candidate keeps its fused score plus a non-negative bonus.
    fused_scores = {row[0]: (row[1], row[2], row[3]) for row in fused}
    for chunk_id, score, vector_rank, lexical_rank in first:
        original = fused_scores[chunk_id]
        assert score >= original[0]
        assert (vector_rank, lexical_rank) == (original[1], original[2])
    assert [row[1] for row in first] == sorted((row[1] for row in first), reverse=True)
