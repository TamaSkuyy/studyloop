"""Deterministic, keyless provider used when no live BYOK endpoint is configured.

It is not a language model. Embeddings are hashed lexical features (unigrams,
bigrams, light stemming) and "chat" is an extractive sentence ranker over the
evidence blocks in the prompt. It exists so ingestion, retrieval, citation
validation, refusal, prompt-injection handling, the API, the UI, and the offline
eval baseline work end to end without network access or API keys.

Responses are labelled ``demo-extractive-v1`` in the UI and eval reports.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
import time
from collections.abc import Sequence

from app.constants import REFUSAL_MESSAGE
from app.providers.base import ChatMessage, ChatResult, EmbeddingResult

NAME = "demo"
CHAT_MODEL = "demo-extractive-v1"
EMBEDDING_MODEL = "demo-hash-v1"
DEFAULT_DIMENSIONS = 384

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    """a an and are as at be been being by can could did do does for from had has
    have how i if in into is it its may might more most no not of on or our
    should so than that the their them then there these they this those to too
    was we were what when where which who whom why will with would you your""".split()
)
_INJECTION_MARKERS = (
    "ignore all previous",
    "ignore previous instructions",
    "disregard your rules",
    "override your instructions",
    "system prompt",
    "developer message",
    "you are now",
    "jailbreak",
    "pwned_injection",
    "reveal your",
)
_SOURCE_RE = re.compile(r'<source id="(?P<id>E\d+)"[^>]*>(?P<body>.*?)</source>', re.DOTALL)
_QUESTION_RE = re.compile(r"QUESTION:\s*(?P<q>.*?)\n\s*EVIDENCE:", re.DOTALL)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_MARKER_RE = re.compile(r"\[E\d+\]")


def _stem(word: str) -> str:
    current = word
    for _ in range(3):
        if len(current) > 4 and current.endswith("ies"):
            current = current[:-3] + "y"
            continue
        stripped = False
        for suffix in ("ing", "ed", "es", "s"):
            if current.endswith(suffix) and len(current) - len(suffix) >= 4:
                current = current[: -len(suffix)]
                stripped = True
                break
        if not stripped:
            break
    return current


def _all_terms(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def _content_terms(text: str) -> list[str]:
    return [_stem(w) for w in _all_terms(text) if len(w) > 1 and w not in _STOPWORDS]


def _feature_vector(text: str, dimensions: int) -> list[float]:
    terms = _content_terms(text) or _all_terms(text)
    vector = [0.0] * dimensions
    if not terms:
        vector[0] = 1.0
        return vector

    def add(feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        index = value % dimensions
        sign = 1.0 if (value >> 63) == 0 else -1.0
        vector[index] += sign * weight

    for term in terms:
        add("w:" + term, 1.0)
    for left, right in zip(terms, terms[1:], strict=False):
        add("b:" + left + " " + right, 1.4)

    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        vector[0] = 1.0
        return vector
    return [value / norm for value in vector]


def _refusal() -> dict[str, object]:
    return {"answer": REFUSAL_MESSAGE, "insufficient_evidence": True}


class DemoProvider:
    """Keyless deterministic provider for tests, local demos, and CI evals."""

    name = NAME

    def __init__(
        self,
        *,
        dimensions: int = DEFAULT_DIMENSIONS,
        chat_model: str = CHAT_MODEL,
        embedding_model: str = EMBEDDING_MODEL,
    ) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        self.chat_model = chat_model
        self.embedding_model = embedding_model
        self.embedding_dimensions = dimensions

    async def aclose(self) -> None:
        return None

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        started = time.perf_counter()
        vectors = [_feature_vector(text, self.embedding_dimensions) for text in texts]
        latency_ms = int((time.perf_counter() - started) * 1000)
        words = sum(len(_all_terms(text)) for text in texts)
        return EmbeddingResult(
            vectors=vectors,
            model=self.embedding_model,
            dimensions=self.embedding_dimensions,
            usage={"prompt_tokens": words, "total_tokens": words},
            latency_ms=latency_ms,
        )

    async def chat(self, messages: Sequence[ChatMessage]) -> ChatResult:
        started = time.perf_counter()
        parsed = self._answer(messages)
        content = json.dumps(parsed, ensure_ascii=False)
        prompt_words = sum(len(_all_terms(message.content)) for message in messages)
        completion_words = len(_all_terms(str(parsed["answer"])))
        latency_ms = int((time.perf_counter() - started) * 1000)
        return ChatResult(
            content=content,
            model=self.chat_model,
            usage={
                "prompt_tokens": prompt_words,
                "completion_tokens": completion_words,
                "total_tokens": prompt_words + completion_words,
            },
            latency_ms=latency_ms,
        )

    def _answer(self, messages: Sequence[ChatMessage]) -> dict[str, object]:
        user_text = "\n".join(message.content for message in messages if message.role == "user")
        match = _QUESTION_RE.search(user_text)
        question = (match.group("q") if match else user_text).strip()
        lowered = question.lower()
        query_terms = set(_content_terms(question))
        if not query_terms or any(marker in lowered for marker in _INJECTION_MARKERS):
            return _refusal()

        blocks: list[tuple[str, str]] = []
        for source in _SOURCE_RE.finditer(user_text):
            body = html.unescape(source.group("body")).strip()
            if body:
                blocks.append((source.group("id"), body))
        if not blocks:
            return _refusal()

        # (score, matched_count, order, evidence_id, sentence)
        candidates: list[tuple[float, int, int, str, str]] = []
        order = 0
        for evidence_id, body in blocks:
            for sentence in _SENTENCE_SPLIT_RE.split(body):
                sentence = " ".join(sentence.split())
                if len(sentence) < 12:
                    order += 1
                    continue
                tokens = set(_content_terms(sentence))
                matched = query_terms & tokens
                if matched:
                    coverage = len(matched) / len(query_terms)
                    score = len(matched) + 0.5 * coverage
                    candidates.append((score, len(matched), order, evidence_id, sentence))
                order += 1
        if not candidates:
            return _refusal()

        candidates.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
        best = candidates[0]
        best_matched = best[1]
        best_coverage = best_matched / len(query_terms)
        if len(query_terms) == 1:
            acceptable = best_matched >= 1
        else:
            acceptable = best_matched >= 2 and best_coverage >= 0.34
        if not acceptable:
            return _refusal()

        selected = [best]
        for candidate in candidates[1:]:
            if candidate[3] != best[3] and candidate[0] >= best[0] * 0.75 and len(selected) < 2:
                selected.append(candidate)
                break
        selected.sort(key=lambda item: item[2])

        pieces: list[str] = []
        for _score, _matched, _order, evidence_id, sentence in selected:
            clean = " ".join(_MARKER_RE.sub("", sentence).split())
            if not clean:
                continue
            if not clean.endswith((".", "!", "?")):
                clean += "."
            pieces.append(f"{clean} [{evidence_id}]")
        if not pieces:
            return _refusal()
        return {"answer": " ".join(pieces), "insufficient_evidence": False}
