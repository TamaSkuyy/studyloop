import pytest

from app.rag.retrieval import RetrievalConfig, fuse_rankings, vector_to_pg_literal


def test_retrieval_config_defaults_and_flags() -> None:
    config = RetrievalConfig().validate()
    assert config.as_dict() == {
        "mode": "hybrid",
        "vector_k": 10,
        "lexical_k": 10,
        "rrf_k": 60,
        "evidence_k": 6,
    }
    assert config.uses_vector and config.uses_lexical
    assert not RetrievalConfig(mode="vector").uses_lexical
    assert not RetrievalConfig(mode="lexical").uses_vector
    assert RetrievalConfig(
        mode="vector", vector_k=1, lexical_k=1, rrf_k=1, evidence_k=20
    ).validate()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "bm25"},
        {"vector_k": 0},
        {"vector_k": 51},
        {"lexical_k": 0},
        {"rrf_k": 1001},
        {"evidence_k": 0},
        {"evidence_k": 21},
        {"vector_k": True},
    ],
)
def test_retrieval_config_rejects_invalid_values(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        RetrievalConfig(**kwargs).validate()  # type: ignore[arg-type]


def test_fuse_rankings_combines_legs_with_rrf() -> None:
    fused = fuse_rankings(["a", "b"], ["b", "c"], limit=10)
    assert [row[0] for row in fused] == ["b", "a", "c"]
    assert fused[0][2:] == (2, 1)
    assert fused[1][2:] == (1, None)
    assert fused[2][2:] == (None, 2)
    assert fused[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_fuse_rankings_is_deterministic_on_ties_and_limits() -> None:
    fused = fuse_rankings(["x"], ["y"], limit=1)
    assert len(fused) == 1
    assert fused[0][0] == "x"
    rows = fuse_rankings(["a", "a", "b"], [], limit=5)
    assert [row[0] for row in rows] == ["a", "b"]
    assert rows[0][2] == 1
    assert rows[1][2] == 3
    assert rows[1][1] == pytest.approx(1 / 63)


def test_vector_to_pg_literal_formats_compact_vector() -> None:
    assert vector_to_pg_literal([0.5, -1, 0.0]) == "[0.5,-1,0]"
