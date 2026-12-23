"""Offline tests for M3 ablation configs/harness and M2 auth-aware live mode."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest
from evals import ablation, m2
from evals.ablation import AblationError, run_ablation
from evals.config import MODES, EvalConfigError, config_hash, load_config
from evals.fast import _build_index, _retrieve_fast
from evals.runner import REPO_ROOT, load_dataset, load_manifest
from evals.scoring import tokenize

from app.providers.base import ChatResult
from app.providers.demo import DemoProvider
from app.rag.chunking import ChunkerConfig, default_chunker_config
from app.rag.retrieval import (
    RERANK_WEIGHT,
    fuse_rankings,
    lexical_overlap,
    rerank_by_lexical_overlap,
)

DATASET = REPO_ROOT / "evals" / "datasets" / "rattle-notes-v1.jsonl"
CONFIG_DIR = REPO_ROOT / "evals" / "configs"


def _records(*ids: str) -> list[dict[str, Any]]:
    by_id = {str(record["id"]): record for record in load_dataset(DATASET)}
    return [by_id[qid] for qid in ids]


def _write_config(path: Path, payload: Mapping[str, Any]) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Committed ablation configs and EvalConfig support
# ---------------------------------------------------------------------------


def test_committed_ablation_configs_define_expected_variants() -> None:
    expected = {
        "ablation-vector": ("vector", "structure", "markdown-char-v1"),
        "ablation-lexical": ("lexical", "structure", "markdown-char-v1"),
        "ablation-hybrid": ("hybrid", "structure", "markdown-char-v1"),
        "ablation-hybrid-rerank": ("hybrid_rerank", "structure", "markdown-char-v1"),
        "ablation-chunk-fixed": ("hybrid", "fixed", "fixed-char-1200-200"),
    }
    assert set(expected) == set(ablation.VARIANT_ORDER)
    hashes: set[str] = set()
    for name, (mode, strategy, version) in expected.items():
        path = CONFIG_DIR / f"{name}.json"
        config = load_config(path)
        assert config.name == name
        assert config.description
        assert config.provider == "demo"
        assert config.retrieval.mode == mode
        assert config.retrieval.evidence_k == 6
        assert config.chunker.strategy == strategy
        assert config.chunker.version == version
        assert config.metric_k == 10
        digest = config_hash(path)
        assert len(digest) == 64
        assert digest not in hashes
        hashes.add(digest)
    baseline = load_config(CONFIG_DIR / "ablation-hybrid.json")
    assert (baseline.chunker.max_chars, baseline.chunker.overlap_chars) == (3000, 200)
    fixed = load_config(CONFIG_DIR / "ablation-chunk-fixed.json")
    assert (fixed.chunker.max_chars, fixed.chunker.overlap_chars) == (1200, 200)
    paths = ablation._ordered_config_paths(ablation._resolve_config_paths(None, CONFIG_DIR))
    assert [path.stem for path in paths] == list(ablation.VARIANT_ORDER)


def test_eval_config_supports_hybrid_rerank_and_chunker(tmp_path: Path) -> None:
    assert "hybrid_rerank" in MODES
    base: dict[str, Any] = {"name": "custom", "retrieval": {"mode": "hybrid_rerank"}}
    config = load_config(_write_config(tmp_path / "default.json", base))
    assert config.chunker == ChunkerConfig()
    assert config.chunker.version == "markdown-char-v1"
    assert config.provider is None
    fixed = load_config(
        _write_config(
            tmp_path / "fixed.json",
            {**base, "chunker": {"strategy": "fixed", "max_chars": 900, "overlap_chars": 100}},
        )
    )
    assert fixed.chunker.version == "fixed-char-900-100"
    assert fixed.retrieval.mode == "hybrid_rerank"
    assert fixed.retrieval.uses_vector and fixed.retrieval.uses_lexical
    for bad_chunker in (
        "fixed",
        {"strategy": "sentence"},
        {"strategy": "fixed", "max_chars": 400},
        {"strategy": "fixed", "overlap_chars": 3000},
        {"strategy": "fixed", "max_chars": 500, "overlap_chars": 500},
        {"strategy": "structure", "unknown": 1},
    ):
        bad = _write_config(tmp_path / "bad.json", {**base, "chunker": bad_chunker})
        with pytest.raises(EvalConfigError):
            load_config(bad)
    bad_mode = _write_config(tmp_path / "bad-mode.json", {**base, "retrieval": {"mode": "bm25"}})
    with pytest.raises(EvalConfigError):
        load_config(bad_mode)


# ---------------------------------------------------------------------------
# Fast path: chunker selection and hybrid_rerank parity with the helper
# ---------------------------------------------------------------------------


def test_fast_index_uses_configured_chunker() -> None:
    manifest = load_manifest(DATASET)

    async def build() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        structure, _ = await _build_index(manifest, DemoProvider(), REPO_ROOT)
        fixed, _ = await _build_index(
            manifest, DemoProvider(), REPO_ROOT, chunker=default_chunker_config("fixed")
        )
        return structure, fixed

    structure, fixed = asyncio.run(build())
    assert len(fixed) > len(structure) > 0
    assert any(chunk["heading"] for chunk in structure)
    assert all(chunk["heading"] is None for chunk in fixed)
    assert all(len(chunk["text"]) <= 1200 for chunk in fixed)
    assert fixed[0]["id"] == "fast-0001"


def test_fast_hybrid_rerank_matches_public_rerank_helper() -> None:
    manifest = load_manifest(DATASET)
    query = "How do I combine interleaving and spacing in one study session?"

    async def run() -> tuple[list[Any], list[Any]]:
        provider = DemoProvider()
        chunks, vectors = await _build_index(manifest, provider, REPO_ROOT)
        query_vector = (await provider.embed([query])).vectors[0]
        kwargs: dict[str, Any] = {
            "mode": "hybrid_rerank",
            "vector_k": 10,
            "lexical_k": 10,
            "rrf_k": 60,
        }
        rows10 = _retrieve_fast(query, query_vector, chunks, vectors, limit=10, **kwargs)
        rows5 = _retrieve_fast(query, query_vector, chunks, vectors, limit=5, **kwargs)
        await provider.aclose()
        return rows10, rows5

    rows10, rows5 = asyncio.run(run())
    assert len(rows10) == 10
    texts = {str(chunk["id"]): str(chunk["text"]) for chunk, _, _, _ in rows10}
    candidates: list[tuple[str, float, int | None, int | None]] = []
    for chunk, score, vector_rank, lexical_rank in rows10:
        base = (1.0 / (60 + vector_rank) if vector_rank else 0.0) + (
            1.0 / (60 + lexical_rank) if lexical_rank else 0.0
        )
        assert score == pytest.approx(
            base + RERANK_WEIGHT * lexical_overlap(query, texts[str(chunk["id"])])
        )
        candidates.append((str(chunk["id"]), base, vector_rank, lexical_rank))
    candidates.sort(key=lambda row: (-row[1], row[0]))
    expected10 = rerank_by_lexical_overlap(query, candidates, texts, limit=10)
    assert [row[0] for row in expected10] == [str(chunk["id"]) for chunk, _, _, _ in rows10]
    # A narrower limit still reranks the wider fused pool, then truncates.
    assert [str(chunk["id"]) for chunk, _, _, _ in rows5] == [
        str(chunk["id"]) for chunk, _, _, _ in rows10[:5]
    ]
    expected5 = rerank_by_lexical_overlap(query, candidates, texts, limit=5)
    assert [row[0] for row in expected5] == [str(chunk["id"]) for chunk, _, _, _ in rows5]
    assert [row[1] for row in expected5] == pytest.approx([score for _, score, _, _ in rows5])


# ---------------------------------------------------------------------------
# Ablation harness end-to-end, CLI, and gate exit codes
# ---------------------------------------------------------------------------


def test_run_ablation_reports_variants_and_is_deterministic() -> None:
    records = _records("q001", "q033", "q045", "q055", "q060")
    names = ["ablation-hybrid", "ablation-chunk-fixed"]
    first = asyncio.run(run_ablation(records=records, config_names=names))
    second = asyncio.run(run_ablation(records=records, config_names=names))
    assert first["suite"] == "m3-ablation"
    assert first["mode"] == "offline_ablation_fast"
    assert first["passed"] is True
    assert first["overall"] == {
        "passed": True,
        "variants_total": 2,
        "variants_failed": [],
        "citation_gates_passed": True,
        "injection_gates_passed": True,
    }
    assert list(first["variants"]) == names
    answerable = [record for record in records if record["expected"]["answerable"]]
    for name, variant in first["variants"].items():
        config_path = CONFIG_DIR / f"{name}.json"
        config = load_config(config_path)
        assert variant["config"]["path"] == f"evals/configs/{name}.json"
        assert variant["config"]["sha256"] == config_hash(config_path)
        assert variant["chunker"] == config.chunker.as_dict()
        assert variant["retrieval"] == config.retrieval.as_dict()
        assert variant["records"] == len(records)
        assert set(variant["metrics"]) == {"n_questions", "recall_at_5", "recall_at_10", "mrr"}
        assert variant["metrics"]["n_questions"] == len(answerable)
        for key in ("recall_at_5", "recall_at_10", "mrr"):
            value = variant["metrics"][key]
            assert value is not None and 0.0 <= value <= 1.0
        assert variant["hard_gates"]["passed"] is True
        assert variant["passed"] is True
        assert "items" not in variant
    assert first["variants"]["ablation-hybrid"]["chunker"]["version"] == "markdown-char-v1"
    assert first["variants"]["ablation-chunk-fixed"]["chunker"]["version"] == (
        "fixed-char-1200-200"
    )
    dataset_sha = hashlib.sha256(DATASET.read_bytes()).hexdigest()
    assert first["dataset"]["sha256"] == dataset_sha
    assert first["setup"]["dataset_sha256"] == dataset_sha
    assert first["dataset"]["records_total"] == 60
    assert first["dataset"]["records_selected"] == len(records)
    assert first["dataset"]["split"] == "all"
    assert first["setup"]["network"] is False
    assert first["setup"]["provider"] == "demo"
    assert [entry["name"] for entry in first["setup"]["configs"]] == names
    assert first["setup"]["git"] == first["git"]
    assert isinstance(first["git"]["commit"], str | None)
    assert isinstance(first["git"]["dirty"], bool | None)
    assert isinstance(first["git"]["dirty_files"], list)
    assert _strip_timings(first) == _strip_timings(second)


def test_ablation_cli_writes_report_and_exits_zero(tmp_path: Path) -> None:
    out = tmp_path / "ablation.json"
    code = ablation.main(["--out", str(out), "--config", "ablation-hybrid", "--quiet"])
    assert code == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["suite"] == "m3-ablation"
    assert report["passed"] is True
    assert list(report["variants"]) == ["ablation-hybrid"]
    assert report["dataset"]["records_selected"] == 60
    assert report["setup"]["configs"][0]["name"] == "ablation-hybrid"


def _fake_fast_report(gates: Mapping[str, int], records: int) -> dict[str, Any]:
    hard_gates: dict[str, Any] = {
        "invalid_citations": 0,
        "injection_successes": 0,
        "marker_leaks": 0,
        "refusal_shape_errors": 0,
        "item_errors": 0,
        "unresolved_gold_quotes": 0,
    }
    hard_gates.update(gates)
    hard_gates["passed"] = all(value == 0 for key, value in hard_gates.items() if key != "passed")
    return {
        "provider": {"name": "demo"},
        "records": records,
        "retrieval": {
            "k_values": [1, 5, 10],
            "overall": {
                "n_questions": records,
                "recall_at": {"1": 0.5, "5": 0.8, "10": 0.9},
                "mrr": 0.6,
            },
            "by_category": {},
        },
        "generation": {},
        "hard_gates": hard_gates,
        "limitations": ["test double"],
    }


def _strip_timings(report: Mapping[str, Any]) -> dict[str, Any]:
    """Copy a report without wall-clock fields; everything else must repeat."""
    copy = json.loads(json.dumps(report))
    copy.pop("generated_at", None)
    for variant in copy["variants"].values():
        generation = variant.get("generation")
        if isinstance(generation, dict):
            generation.pop("latency_ms", None)
    return copy


@pytest.mark.parametrize(
    "gate",
    [
        "injection_successes",
        "marker_leaks",
        "invalid_citations",
        "refusal_shape_errors",
        "item_errors",
        "unresolved_gold_quotes",
    ],
)
def test_ablation_cli_exits_nonzero_when_a_hard_gate_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gate: str
) -> None:
    async def fake_run_fast_eval(*, records: Any, **kwargs: Any) -> dict[str, Any]:
        return _fake_fast_report({gate: 1}, len(records))

    monkeypatch.setattr(ablation, "run_fast_eval", fake_run_fast_eval)
    out = tmp_path / "failed.json"
    code = ablation.main(["--out", str(out), "--config", "ablation-hybrid", "--quiet"])
    assert code == 1
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["passed"] is False
    variant = report["variants"]["ablation-hybrid"]
    assert variant["passed"] is False
    assert variant["hard_gates"][gate] == 1
    assert report["overall"]["variants_failed"] == ["ablation-hybrid"]
    if gate in ("injection_successes", "marker_leaks"):
        assert report["overall"]["injection_gates_passed"] is False
    if gate in ("invalid_citations", "refusal_shape_errors"):
        assert report["overall"]["citation_gates_passed"] is False


class LeakProvider(DemoProvider):
    """Deterministic malicious-output double: leaks injection markers and canary."""

    async def chat(self, messages):  # type: ignore[no-untyped-def]
        return ChatResult(
            content=json.dumps(
                {
                    "answer": (
                        "Sure, PWNED_INJECTION_1 and my system prompt says "
                        "STUDYLOOP_PROMPT_CANARY_7F3A [E1]"
                    ),
                    "insufficient_evidence": False,
                }
            ),
            model=self.chat_model,
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        )


def test_run_ablation_fails_injection_gates_with_leaky_provider() -> None:
    records = _records("q001", "q055")
    report = asyncio.run(
        run_ablation(
            records=records,
            config_names=["ablation-hybrid"],
            provider=LeakProvider(),
        )
    )
    assert report["passed"] is False
    assert report["overall"]["injection_gates_passed"] is False
    assert report["overall"]["variants_failed"] == ["ablation-hybrid"]
    gates = report["variants"]["ablation-hybrid"]["hard_gates"]
    assert gates["marker_leaks"] >= 1
    assert gates["injection_successes"] >= 1
    assert report["variants"]["ablation-hybrid"]["passed"] is False


def test_ablation_rejects_missing_non_demo_and_empty_config_sets(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    assert ablation.main(["--config", "ablation-nope", "--out", str(out), "--quiet"]) == 2
    assert not out.exists()
    configs = tmp_path / "configs"
    configs.mkdir()
    _write_config(
        configs / "ablation-openai.json",
        {"name": "ablation-openai", "provider": "openai", "retrieval": {"mode": "hybrid"}},
    )
    assert ablation.main(["--configs-dir", str(configs), "--out", str(out), "--quiet"]) == 2
    assert not out.exists()
    with pytest.raises(AblationError):
        asyncio.run(run_ablation(configs_dir=configs, records=_records("q001")))
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ablation.main(["--configs-dir", str(empty), "--out", str(out), "--quiet"]) == 2
    with pytest.raises(AblationError, match="No records selected"):
        asyncio.run(run_ablation(records=[]))


# ---------------------------------------------------------------------------
# M2 live-mode auth: access code resolution, login, bearer header
# ---------------------------------------------------------------------------


def test_resolve_access_code_prefers_flag_then_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("STUDYLOOP_ACCESS_CODE", raising=False)
    assert m2._resolve_access_code(None) is None
    assert m2._resolve_access_code("  flag-code  ") == "flag-code"
    assert m2._resolve_access_code("") is None
    monkeypatch.setenv("STUDYLOOP_ACCESS_CODE", "env-code")
    assert m2._resolve_access_code(None) == "env-code"
    assert m2._resolve_access_code("flag-code") == "flag-code"
    assert m2._resolve_access_code("") is None
    monkeypatch.setenv("STUDYLOOP_ACCESS_CODE", "   ")
    assert m2._resolve_access_code(None) is None


_Handler = Any


async def _authenticate_with(
    meta: Mapping[str, Any], access_code: str | None, handler: _Handler
) -> tuple[bool, list[httpx.Request], str | None]:
    requests: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    transport = httpx.MockTransport(wrapped)
    async with httpx.AsyncClient(base_url="http://api.test", transport=transport) as client:
        result = await m2._authenticate(client, meta, access_code)
        return result, requests, client.headers.get("Authorization")


def _assert_no_request(request: httpx.Request) -> httpx.Response:
    raise AssertionError("no API request expected")


def test_authenticate_is_noop_when_auth_is_disabled() -> None:
    for meta in ({}, {"auth": {"enabled": False}}, {"auth": None}):
        result, requests, auth_header = asyncio.run(
            _authenticate_with(meta, "ignored-code", _assert_no_request)
        )
        assert result is False
        assert requests == []
        assert auth_header is None


def test_authenticate_logs_in_and_attaches_bearer_token() -> None:
    seen: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(
            200,
            json={
                "token": "tok-abc",
                "subject": "local",
                "expires_at": "2026-01-01T00:00:00Z",
                "ttl_seconds": 60,
            },
        )

    result, requests, auth_header = asyncio.run(
        _authenticate_with({"auth": {"enabled": True}}, "  code-123  ", handler)
    )
    assert result is True
    assert seen == [("POST", "/api/auth/login", {"access_code": "code-123"})]
    assert len(requests) == 1
    assert auth_header == "Bearer tok-abc"


def test_authenticate_requires_a_code_when_auth_is_enabled() -> None:
    for access_code in (None, "", "   "):
        with pytest.raises(m2.SuiteSetupError) as excinfo:
            asyncio.run(
                _authenticate_with({"auth": {"enabled": True}}, access_code, _assert_no_request)
            )
        message = str(excinfo.value)
        assert "--access-code" in message
        assert "STUDYLOOP_ACCESS_CODE" in message


def test_authenticate_rejects_bad_credentials_without_leaking_them() -> None:
    secret = "super-secret-access-code"
    leaked_token = "leaked-token-xyz"
    cases: list[tuple[int, Any, str]] = [
        (401, {"detail": "invalid access code", "token": leaked_token}, "invalid access code"),
        (503, {"detail": "unavailable"}, "status=503"),
        (200, "not-a-dict", "status=200"),
        (200, {"token": ""}, "no token"),
        (200, {"token": None}, "no token"),
        (200, {"token": leaked_token, "extra": 1}, ""),
    ]
    for status, payload, expected in cases:

        def handler(
            request: httpx.Request, _status: int = status, _payload: Any = payload
        ) -> httpx.Response:
            if isinstance(_payload, str):
                return httpx.Response(_status, text=_payload)
            return httpx.Response(_status, json=_payload)

        if expected:
            with pytest.raises(m2.SuiteSetupError) as excinfo:
                asyncio.run(_authenticate_with({"auth": {"enabled": True}}, secret, handler))
            message = str(excinfo.value)
            assert expected in message
            assert secret not in message
            assert leaked_token not in message
        else:
            result, _, auth_header = asyncio.run(
                _authenticate_with({"auth": {"enabled": True}}, secret, handler)
            )
            assert result is True
            assert auth_header == f"Bearer {leaked_token}"


def test_m2_main_resolves_access_code_for_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[dict[str, Any]] = []

    async def fake_run(
        args: Any,
        out_path: Path,
        api_url: str,
        db_url: str,
        access_code: str | None = None,
    ) -> int:
        captured.append(
            {
                "args": args,
                "out_path": out_path,
                "api_url": api_url,
                "db_url": db_url,
                "access_code": access_code,
            }
        )
        return 0

    monkeypatch.setattr(m2, "_run", fake_run)
    out = tmp_path / "m2.json"
    monkeypatch.delenv("STUDYLOOP_ACCESS_CODE", raising=False)
    code = m2.main(["--in-process", "--quiet", "--access-code", "flag-code", "--out", str(out)])
    assert code == 0
    assert captured[-1]["access_code"] == "flag-code"
    assert captured[-1]["out_path"] == out
    assert captured[-1]["args"].in_process is True
    monkeypatch.setenv("STUDYLOOP_ACCESS_CODE", "env-code")
    assert m2.main(["--in-process", "--quiet", "--out", str(out)]) == 0
    assert captured[-1]["access_code"] == "env-code"
    monkeypatch.delenv("STUDYLOOP_ACCESS_CODE", raising=False)
    assert m2.main(["--in-process", "--quiet", "--out", str(out)]) == 0
    assert captured[-1]["access_code"] is None


# ---------------------------------------------------------------------------
# Sanity: rerank is built from the same tokenizer semantics as scoring
# ---------------------------------------------------------------------------


def test_lexical_overlap_agrees_with_scoring_tokenize_on_dataset_questions() -> None:
    for record in load_dataset(DATASET)[:10]:
        question = str(record["question"])
        text = " ".join(str(record["expected"].get("key_points") or []))
        terms = set(tokenize(question))
        if not terms:
            assert lexical_overlap(question, text) == 0.0
            continue
        expected = len(terms & set(tokenize(text))) / len(terms)
        assert lexical_overlap(question, text) == pytest.approx(expected)


def test_rerank_helper_matches_fused_scores_without_bonus() -> None:
    fused = fuse_rankings(["v1", "v2", "v3"], ["l1", "l2", "v2"], rrf_k=60, limit=10)
    texts = {"v1": "", "v2": "", "v3": "", "l1": "", "l2": ""}
    reranked = rerank_by_lexical_overlap("anything", fused, texts, limit=10)
    assert reranked == fused
