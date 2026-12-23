"""Load and validate evaluation configuration files (JSON, no extra deps)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.rag.chunking import ChunkerConfig
from app.rag.retrieval import RetrievalConfig

SPLITS = ("dev", "test")
MODES = ("hybrid", "vector", "lexical", "hybrid_rerank")


class EvalConfigError(ValueError):
    """Raised when an evaluation config file is malformed."""


@dataclass(frozen=True)
class EvalConfig:
    name: str
    description: str
    retrieval: RetrievalConfig
    provider: str | None = None
    split: str | None = None
    limit: int | None = None
    metric_k: int = 10
    chunker: ChunkerConfig = field(default_factory=ChunkerConfig)


def load_config(path: Path) -> EvalConfig:
    raw_bytes = path.read_bytes()
    try:
        raw: Any = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvalConfigError(f"Config {path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise EvalConfigError("Config root must be a JSON object.")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise EvalConfigError("Config 'name' must be a non-empty string.")
    description = raw.get("description", "")
    if not isinstance(description, str):
        raise EvalConfigError("Config 'description' must be a string.")
    retrieval_raw = raw.get("retrieval")
    if not isinstance(retrieval_raw, dict):
        raise EvalConfigError("Config 'retrieval' must be an object.")
    try:
        retrieval = RetrievalConfig(**retrieval_raw).validate()
    except (TypeError, ValueError) as exc:
        raise EvalConfigError(f"Invalid retrieval config: {exc}") from exc
    chunker_raw = raw.get("chunker")
    if chunker_raw is None:
        chunker = ChunkerConfig()
    elif not isinstance(chunker_raw, dict):
        raise EvalConfigError("Config 'chunker' must be an object.")
    else:
        try:
            chunker = ChunkerConfig(**chunker_raw).validate()
        except (TypeError, ValueError) as exc:
            raise EvalConfigError(f"Invalid chunker config: {exc}") from exc
    provider = raw.get("provider")
    if provider is not None and provider not in ("demo", "openai", "auto"):
        raise EvalConfigError("Config 'provider' must be demo, openai, auto, or omitted.")
    split = raw.get("split")
    if split is not None and split not in SPLITS:
        raise EvalConfigError("Config 'split' must be dev, test, or omitted.")
    limit = raw.get("limit")
    if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool) or limit < 1):
        raise EvalConfigError("Config 'limit' must be a positive integer or omitted.")
    metric_k = raw.get("metric_k", 10)
    if not isinstance(metric_k, int) or isinstance(metric_k, bool) or metric_k < 10:
        raise EvalConfigError("Config 'metric_k' must be an integer >= 10.")
    return EvalConfig(
        name=name.strip(),
        description=description,
        retrieval=retrieval,
        provider=provider,
        split=split,
        limit=limit,
        metric_k=metric_k,
        chunker=chunker,
    )


def config_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
