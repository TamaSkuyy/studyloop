from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from evals.runner import EvalRunError, load_dataset, load_manifest, run_evaluation

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET = REPO_ROOT / "evals" / "datasets" / "rattle-notes-v1.jsonl"


def test_dataset_and_manifest_load_and_match_counts() -> None:
    records = load_dataset(DATASET)
    manifest = load_manifest(DATASET)
    assert len(records) == 60
    assert manifest["counts"]["total"] == 60
    assert {r["split"] for r in records} == {"dev", "test"}
    assert len({r["id"] for r in records}) == 60
    assert len(manifest["source_documents"]) == 8


def test_dataset_validation_rejects_bad_records(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"id": "q1", "category": "direct", "split": "dev", "question": "?"}\n')
    with pytest.raises(EvalRunError):
        load_dataset(bad)
    missing = tmp_path / "missing.jsonl"
    with pytest.raises(EvalRunError):
        load_dataset(missing)


def test_run_evaluation_rejects_missing_config() -> None:
    config = REPO_ROOT / "evals" / "configs" / "does-not-exist.json"

    async def attempt() -> None:
        await run_evaluation(config_path=config)

    with pytest.raises(EvalRunError):
        asyncio.run(attempt())


def test_manifest_hashes_cover_corpus_files() -> None:
    manifest = load_manifest(DATASET)
    for doc in manifest["source_documents"]:
        path = REPO_ROOT / doc["path"]
        assert path.is_file(), doc["path"]
        assert len(doc["sha256"]) == 64
