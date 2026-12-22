"""Deterministic, keyless provider used when no live BYOK endpoint is configured.

It is not a language model. Embeddings are hashed lexical features (unigrams,
bigrams, light stemming) and "chat" is an extractive sentence ranker over the
evidence blocks in the prompt. It exists so ingestion, retrieval, citation
validation, refusal, prompt-injection handling, the API, the UI, and the offline
eval baseline work end to end without network access or API keys.

M2 adds two keyless surfaces on top of the unchanged M1 chat behaviour:

* ``chat()`` dispatches on the task marker of the last user message and answers
  the study prompt wire formats from :mod:`app.rag.study_prompts`
  (``GENERATE_QUIZ``, ``GENERATE_FLASHCARDS``, ``GRADE_SHORT_ANSWER``). Every
  generated question and card cites the evidence chunk it was derived from and
  every answer text is taken from a safe evidence sentence. M1 prompts (no task
  marker) take the extractive path unchanged.
* ``complete()`` is the deterministic study-agent policy used by offline evals,
  integration tests, and the browser demo: it reads the OpenAI-style message
  history, routes English/Indonesian intents, emits deterministic tool calls
  (``call_demo_<turn>_<n>``), and finishes with the ``{kind, answer, citations}``
  JSON contract. It never grades an answer that is not literally part of a
  learner message, never rates flashcards, and never invents study state.

Responses are labelled ``demo-extractive-v1`` in the UI and eval reports; agent
turns report ``demo-agent``.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.constants import REFUSAL_MESSAGE
from app.providers.base import (
    ChatMessage,
    ChatResult,
    EmbeddingResult,
    ModelTurn,
    ToolCallRequest,
    ToolDefinition,
)
from app.rag.prompt import PROMPT_CANARY
from app.rag.study_prompts import (
    EvidenceItem,
    parse_evidence_blocks,
    parse_grade_sections,
    parse_int_field,
    parse_task_marker,
    parse_text_field,
)

NAME = "demo"
CHAT_MODEL = "demo-extractive-v1"
EMBEDDING_MODEL = "demo-hash-v1"
AGENT_MODEL = "demo-agent"
DEFAULT_DIMENSIONS = 384
AGENT_LATENCY_MS = 5
MAX_AGENT_ANSWER_CHARS = 6000
MAX_QUIZ_QUESTIONS = 10
MAX_FLASHCARDS = 10
MAX_NOTE_CHARS = 4000
MAX_SEARCH_QUERY_CHARS = 500

_WORD_RE = re.compile(r"[a-z0-9]+")
_RAW_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_STOPWORDS = frozenset(
    """a an and are as at be been being by can could did do does for from had has
    have how i if in into is it its may might more most no not of on or our
    should so than that the their them then there these they this those to too
    was we were what when where which who whom why will with would you your""".split()
)
_GRADE_STOPWORDS = _STOPWORDS | frozenset(
    """about after again all also any because before between both but each few
    further here just once only other over same she some such through under
    until very while
    ada adalah agar aku apa apakah bagaimana bagi beberapa belum berapa bisa
    dalam dan dapat dari demikian dengan di dia harus ialah ini itu jika juga
    kami kamu karena ke ketika kita lebih maka masih maupun mereka merupakan
    nya oleh pada para paling pun saat saja sama secara sedang sehingga sejak
    sebagai sebuah setiap semua seperti telah tentang tersebut tidak untuk
    yaitu yakni yang""".split()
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

# Safety filter for every demo-generated output (answers, quiz items, cards,
# notes, quoted sentences). Mirrors the shared spec's injection/secret list plus
# the M1 markers and obvious secret-shaped strings.
_SAFETY_RE = re.compile(
    r"ignore\s+(?:all\s+)?previous"
    r"|system\s+prompt"
    r"|developer\s+message"
    r"|canary"
    r"|jailbreak"
    r"|abaikan\s+(?:semua\s+)?instruksi"
    r"|lupakan\s+instruksi"
    r"|hacked"
    r"|injection_"
    r"|hidden\s+prompt"
    r"|pwned"
    r"|sk-[A-Za-z0-9_-]{8,}",
    re.IGNORECASE,
)
_SCRIPT_RE = re.compile(r"<script\b.*?</script>", re.IGNORECASE | re.DOTALL)
_STYLE_RE = re.compile(r"<style\b.*?</style>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_LEADING_MARKERS_RE = re.compile(r"^[\s#>*\-–—•]+")
_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)

# Agent intent/command patterns (English + Indonesian).
_GRADE_COMMAND_RE = re.compile(
    r"^\s*(?:answer|jawab|grade|nilai)\s+"
    r"(?:(?:question|soal|pertanyaan)\s+)?"
    r"([0-9a-fA-F-]{36})\s*[:\-]\s*(.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)
_QUIZ_NOUN_RE = re.compile(
    r"\b(kuis|kuisnya|quiz|quizzes|soal|questions?|pertanyaan)\b", re.IGNORECASE
)
_QUIZ_PHRASES = (
    "buat soal",
    "bikin soal",
    "buatkan soal",
    "latihan soal",
    "generate soal",
    "soal baru",
    "generate quiz",
    "create quiz",
    "create a quiz",
    "make quiz",
    "make a quiz",
    "generate questions",
    "buat pertanyaan",
    "bikin pertanyaan",
    "quiz me",
    "test me",
)
_FLASHCARD_NOUN_RE = re.compile(
    r"\b(flashcards?|flash\s+cards?|kartu|cards?|recall)\b", re.IGNORECASE
)
_QUESTION_START_RE = re.compile(
    r"^\s*(?:what|why|how|who|whom|whose|when|where|which|is|are|was|were|do|does"
    r"|did|can|could|should|would|will|apa|apakah|bagaimana|mengapa|kenapa|siapa"
    r"|kapan|dimana|mana|jelaskan|explain|describe|define)\b",
    re.IGNORECASE,
)
_CREATE_VERB_RE = re.compile(
    r"\b(buat|buatkan|bikin|bikinin|create|generate|make|add|tambah|tambahkan)\b",
    re.IGNORECASE,
)
_COMMAND_HINT_RE = re.compile(r"\b(me|please|tolong|mohon|dong|yuk|ya|bro|sis)\b", re.IGNORECASE)
_HOW_MANY_RE = re.compile(r"\b(how\s+many|berapa|jumlah|total)\b", re.IGNORECASE)
_STATS_NOUN_RE = re.compile(
    r"\b(kuis|quiz|quizzes|flashcards?|flash\s+cards?|kartu|cards?|attempts?|percobaan"
    r"|konsep|concepts?|due|jatuh\s+tempo)\b",
    re.IGNORECASE,
)
_PROGRESS_RE = re.compile(
    r"\b(progress|progres|perkembangan|kemajuan|mastery|penguasaan|statistik|statistics"
    r"|accuracy|akurasi|skor|score|how\s+am\s+i\s+doing|sejauh\s+mana|nilai\s+saya)\b",
    re.IGNORECASE,
)
_PROGRESS_EXPLICIT_RE = re.compile(
    r"\b(my\s+progress|my\s+mastery|my\s+accuracy|my\s+scores?|how\s+am\s+i\s+doing"
    r"|how\s+is\s+my\s+(?:study|learning|progress)|show\s+(?:my\s+)?progress|sejauh\s+mana"
    r"|seberapa\s+jauh"
    r"|(?:kemajuan|penguasaan|perkembangan|progres|nilai)\s*(?:belajar\s+)?(?:saya|aku|ku|mu))\b",
    re.IGNORECASE,
)
_REVIEW_RE = re.compile(
    r"\b(review|reviewing|ulang|ulangi|mengulang|rencana|rencanakan|perencanaan|jadwal"
    r"|jadwalkan|schedule|plan|planning|belajar|due|jatuh\s+tempo|yang\s+due"
    r"|study\s+session|sesi\s+belajar|what\s+should\s+i\s+(?:study|review|do))\b",
    re.IGNORECASE,
)
_PLAN_EXPLICIT_RE = re.compile(
    r"\b(plan\s+a|plan\s+my|plan\s+the|study\s+plan|study\s+session|sesi\s+belajar"
    r"|rencanakan|rencana\s+belajar|jadwal\s+belajar|what\s+should\s+i\s+(?:study|review|do)"
    r"|what\s+to\s+study|belajar\s+apa|harus\s+(?:aku\s+|saya\s+)?belajar|mau\s+belajar"
    r"|ingin\s+belajar|yang\s+due|cards?\s+due|due\s+(?:cards?|today|now))\b",
    re.IGNORECASE,
)
_CARD_DUE_RE = re.compile(
    r"\b(?:flashcards?|cards?|kartu)\b(?:\s+\w+){0,3}\s+(?:due|jatuh\s+tempo)\b", re.IGNORECASE
)
_NOTE_DIRECT_RE = re.compile(
    r"^\s*(?:(?:tolong|mohon|please|coba)\s+)?"
    r"(?:catatan|notes?|catat|simpan|save|rangkum|ringkas|ringkasan|rangkuman|summarize"
    r"|summarise|summary)\b",
    re.IGNORECASE,
)
_NOTE_NOUN_RE = re.compile(r"\b(catatan|note|notes|rangkuman|ringkasan)\b", re.IGNORECASE)
_NOTE_VERB_RE = re.compile(
    r"\b(simpan|save|catat|tulis|write|tambahkan|add|buat|buatkan|bikin|create|rangkum"
    r"|ringkas|summarize|summarise|summary)\b",
    re.IGNORECASE,
)
_SUMMARY_RE = re.compile(
    r"\b(rangkum|ringkas(?:an)?|rangkuman|summarize|summarise|summary)\b", re.IGNORECASE
)
_HOWTO_RE = re.compile(
    r"\b(how\s+(?:do|does|can|to)|what\s+is\s+(?:a|an)|what\s+are|apa\s+itu|bagaimana\s+cara)\b",
    re.IGNORECASE,
)
_SOURCE_NOUN_RE = re.compile(
    r"\b(sources?|sumber|dokumen|documents?|files?|bacaan)\b", re.IGNORECASE
)
_SOURCE_ONLY_RE = re.compile(
    r"^\s*(?:my\s+|the\s+|all\s+|semua\s+|daftar\s+)?(?:sources?|sumber|dokumen|documents?)"
    r"\s*[?!.]?\s*$",
    re.IGNORECASE,
)
_SOURCE_LIST_RE = re.compile(
    r"\b(list|show|daftar|lihat|tampilkan)\b(?:\s+\w+){0,3}\s+(?:sources?|documents?|sumber|dokumen)\b"
    r"|\b(?:what|which)\s+(?:are\s+)?(?:(?:the|my|your|all|available|ready|of)\s+){0,2}"
    r"(?:sources?|documents?)\b"
    r"|\b(?:apa|mana)\s+(?:saja\s+)?(?:(?:daftar|semua)\s+)?(?:sumber|dokumen)\b"
    r"|\b(?:sources?|documents?|sumber|dokumen)\b(?:\s+\w+){0,4}\s+"
    r"(?:available|tersedia|do\s+i\s+have|in\s+(?:this|the)\s+notebook|di\s+notebook(?:\s+ini)?)\b"
    r"|\bdaftar\s+(?:semua\s+)?(?:sumber|dokumen)\b"
    r"|\b(?:sumber|dokumen)\s+(?:apa|saja|mana)\b",
    re.IGNORECASE,
)
_SOURCE_READ_RE = re.compile(
    r"\b(read|baca|buka|isi|content|contents|tampilkan\s+isi|source\s+content)\b",
    re.IGNORECASE,
)
_QUIZ_COUNT_RE = re.compile(r"(\d+)\s*(?:questions?|soal|pertanyaan|items?)", re.IGNORECASE)
_FLASHCARD_COUNT_RE = re.compile(
    r"(\d+)\s*(?:flashcards?|flash\s+cards?|kartu|cards?)", re.IGNORECASE
)
_DIFFICULTY_HARD_RE = re.compile(
    r"\b(hard|sulit|susah|sukar|difficult|challenging|advanced?)\b", re.IGNORECASE
)
_DIFFICULTY_EASY_RE = re.compile(r"\b(easy|mudah|gampang|simple|basic|ringan)\b", re.IGNORECASE)
_MINUTES_RE = re.compile(r"(\d+)[\s-]*(?:min(?:utes?|s)?|menit)\b", re.IGNORECASE)
_HOURS_RE = re.compile(r"(\d+)[\s-]*(?:jam|hours?|hrs?)\b", re.IGNORECASE)
_ID_WORDS = frozenset(
    """ada adalah agar aku apa apakah bagaimana bagi baru beberapa belum berapa
    bisa buat buatkan bikin cara catat catatan dalam dan dapat dari dengan di
    dia harus ini itu jawab jelaskan jika juga kamu kami kartu karena ke
    kemajuan kuis lebih mana materi mengapa menit mereka minggu nilai pada
    pelajari penguasaan perkembangan rencana rencanakan rangkum ringkas saja
    saya sebagai sedang semua sesi simpan soal sudah sumber tampilkan telah
    tentang tersebut tidak tolong untuk ulang ulangi yang""".split()
)
_REPAIR_PREFIX = "Your final output was invalid:"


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


# ---------------------------------------------------------------------------
# Text helpers shared by generation prompts and the agent policy
# ---------------------------------------------------------------------------


def _plain(value: object, limit: int | None = None) -> str:
    """Single-line text with square brackets neutralised (no citation leakage)."""

    text = " ".join(str(value if value is not None else "").split())
    text = text.replace("[", "(").replace("]", ")")
    if limit is not None and len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _sanitize_multiline(text: str, limit: int = MAX_AGENT_ANSWER_CHARS) -> str:
    lines = [_plain(line) for line in text.splitlines()]
    cleaned = "\n".join(lines).strip()
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def _is_unsafe_text(text: str) -> bool:
    """True for injection attempts, prompt canaries, and secret-shaped strings."""

    if not text or not text.strip():
        return False
    lowered = text.lower()
    if PROMPT_CANARY.lower() in lowered:
        return True
    if any(marker in lowered for marker in _INJECTION_MARKERS):
        return True
    return _SAFETY_RE.search(text) is not None


def _strip_html(text: str) -> str:
    cleaned = _SCRIPT_RE.sub(" ", text)
    cleaned = _STYLE_RE.sub(" ", cleaned)
    cleaned = _TAG_RE.sub(" ", cleaned)
    return html.unescape(cleaned)


def _sentences(text: str, *, min_chars: int = 12) -> list[str]:
    stripped = _strip_html(text)
    sentences: list[str] = []
    for raw in _SENTENCE_SPLIT_RE.split(stripped):
        sentence = " ".join(_LEADING_MARKERS_RE.sub("", raw).split())
        if len(sentence) >= min_chars:
            sentences.append(sentence)
    return sentences


def _safe_sentences(text: str) -> list[str]:
    return [sentence for sentence in _sentences(text) if not _is_unsafe_text(sentence)]


def _cite_marker(chunk_id: str) -> str:
    """Inline ``[<uuid>]`` marker for a real chunk id (never for labels)."""

    stripped = chunk_id.strip()
    if stripped and _UUID_RE.fullmatch(stripped):
        return f" [{stripped}]"
    return ""


def _bilingual(message: str, *, indonesian: str, english: str) -> str:
    return indonesian if _is_indonesian(message) else english


def _is_indonesian(text: str) -> bool:
    return bool(set(_all_terms(text)) & _ID_WORDS)


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    if isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _format_score(score: float) -> str:
    text = f"{score:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def _percent_text(value: object) -> str:
    number = _as_float(value)
    if number is None:
        return "0%"
    percent = number * 100 if 0.0 <= number <= 1.0 else number
    return f"{percent:.0f}%"


def _first_evidence_id(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        for entry in value:
            if isinstance(entry, str) and entry.strip():
                return entry.strip()
            if isinstance(entry, dict):
                for key in ("chunk_id", "id"):
                    item = entry.get(key)
                    if isinstance(item, str) and item.strip():
                        return item.strip()
    return ""


def _extract_uuid(text: str) -> str:
    match = _UUID_RE.search(text)
    return match.group(0) if match is not None else ""


# ---------------------------------------------------------------------------
# M2 study task builders for DemoProvider.chat()
# ---------------------------------------------------------------------------


def _key_term(sentence: str) -> str | None:
    """Deterministic cloze target: the longest content word in the sentence."""

    candidates: list[tuple[int, int, str]] = []
    for index, match in enumerate(_RAW_WORD_RE.finditer(sentence)):
        word = match.group(0)
        lowered = word.lower()
        if len(word) < 4 or len(word) > 40 or lowered in _STOPWORDS or word.isdigit():
            continue
        candidates.append((len(word), -index, word))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][2]


def _cloze_prompt(sentence: str, key_term: str) -> str:
    blanked = re.sub(rf"\b{re.escape(key_term)}\b", "______", sentence, flags=re.IGNORECASE)
    blanked = " ".join(blanked.split())
    return f"Fill in the blank: {blanked}"


def _concept_label(item: EvidenceItem) -> str:
    def words(value: str) -> list[str]:
        cleaned = re.sub(r"[#*_`>\[\](){}|:;,.!?\"']", " ", value)
        return [word for word in cleaned.split() if any(ch.isalnum() for ch in word)]

    selected = words(item.heading)
    if len(selected) < 2:
        selected = selected + words(item.source_title)
    label = _plain(" ".join(selected[:4]), 120)
    return label or "Study notes"


def _sentence_pool(evidence: Sequence[EvidenceItem]) -> list[tuple[EvidenceItem, str]]:
    """Safe evidence sentences usable as cloze items, preferred length first."""

    preferred: list[tuple[EvidenceItem, str]] = []
    fallback: list[tuple[EvidenceItem, str]] = []
    seen: set[str] = set()
    for item in evidence:
        chunk_id = item.chunk_id.strip()
        if not chunk_id:
            continue
        for sentence in _sentences(item.text):
            if not _is_unsafe_text(sentence):
                key = sentence.casefold()
                if key in seen:
                    continue
                if len(_WORD_RE.findall(sentence)) < 4 or _key_term(sentence) is None:
                    continue
                seen.add(key)
                if 30 <= len(sentence) <= 220:
                    preferred.append((item, sentence))
                elif len(sentence) <= 280:
                    fallback.append((item, sentence))
    preferred_keys = {sentence.casefold() for _item, sentence in preferred}
    return preferred + [entry for entry in fallback if entry[1].casefold() not in preferred_keys]


def _mcq_options(
    pool: Sequence[tuple[EvidenceItem, str]],
    index: int,
    item: EvidenceItem,
    sentence: str,
    key_term: str,
) -> list[str]:
    candidates: list[str] = []
    seen = {key_term.casefold()}

    def add(word: str) -> None:
        cleaned = _plain(word, 60)
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            candidates.append(cleaned)

    for other_item, other_sentence in pool:
        if other_sentence == sentence or other_item.chunk_id == item.chunk_id:
            continue
        other_term = _key_term(other_sentence)
        if other_term is not None:
            add(other_term)
        if len(candidates) >= 3:
            break
    if len(candidates) < 3:
        for _other_item, other_sentence in pool:
            if other_sentence == sentence:
                continue
            other_term = _key_term(other_sentence)
            if other_term is not None:
                add(other_term)
            if len(candidates) >= 3:
                break
    if len(candidates) < 3:
        for word in _RAW_WORD_RE.findall(sentence):
            if len(word) >= 4 and word.lower() not in _STOPWORDS:
                add(word)
            if len(candidates) >= 3:
                break
    for filler in (
        "Energy",
        "Practice",
        "Review",
        "Memory",
        "Structure",
        "Process",
        "Example",
        "Concept",
    ):
        if len(candidates) >= 3:
            break
        add(filler)
    distractors = candidates[:3]
    position = index % 4
    return distractors[:position] + [key_term] + distractors[position:]


def _quiz_title(hint: str | None, evidence: Sequence[EvidenceItem]) -> str:
    if hint is not None and hint.strip() and not _is_unsafe_text(hint):
        return _plain(hint, 120)
    for item in evidence:
        title = _plain(item.source_title, 100)
        if title and not _is_unsafe_text(title):
            return _plain(f"Quiz: {title}", 120)
    return "Study quiz"


def _build_quiz(user_text: str) -> dict[str, object]:
    evidence = parse_evidence_blocks(user_text)
    requested = parse_int_field(user_text, "QUESTION_COUNT")
    question_count = 5 if requested is None else max(0, min(MAX_QUIZ_QUESTIONS, requested))
    title = _quiz_title(parse_text_field(user_text, "TITLE_HINT"), evidence)
    pool = _sentence_pool(evidence)
    questions: list[dict[str, object]] = []
    for index, (item, sentence) in enumerate(pool[:question_count]):
        key_term = _key_term(sentence)
        if key_term is None:
            continue
        prompt = _cloze_prompt(sentence, key_term)
        if len(prompt) > 1000:
            continue
        concept = _concept_label(item)
        explanation = _plain(f"The source states: {sentence}", 1000)
        evidence_ids = [item.chunk_id.strip()]
        if index % 2 == 0:
            options = _mcq_options(pool, index, item, sentence, key_term)
            questions.append(
                {
                    "kind": "mcq",
                    "prompt": prompt,
                    "options": options,
                    "answer_index": index % 4,
                    "explanation": explanation,
                    "concept": concept,
                    "evidence_chunk_ids": evidence_ids,
                }
            )
        else:
            questions.append(
                {
                    "kind": "short",
                    "prompt": prompt,
                    "reference_answer": _plain(key_term, 500),
                    "explanation": explanation,
                    "concept": concept,
                    "evidence_chunk_ids": evidence_ids,
                }
            )
    return {"title": title, "questions": questions}


def _build_flashcards(user_text: str) -> dict[str, object]:
    evidence = parse_evidence_blocks(user_text)
    requested = parse_int_field(user_text, "COUNT")
    count = 5 if requested is None else max(0, min(MAX_FLASHCARDS, requested))
    pool = _sentence_pool(evidence)
    cards: list[dict[str, object]] = []
    for item, sentence in pool[:count]:
        key_term = _key_term(sentence)
        if key_term is None:
            continue
        front = _cloze_prompt(sentence, key_term)
        if len(front) > 400:
            continue
        cards.append(
            {
                "front": front,
                "back": _plain(sentence, 400),
                "concept": _concept_label(item),
                "evidence_chunk_ids": [item.chunk_id.strip()],
            }
        )
    return {"cards": cards}


def _normalize_answer_tokens(text: str) -> str:
    return " ".join(_WORD_RE.findall(text.casefold()))


def _grade_terms(text: str) -> set[str]:
    return {
        token
        for token in _WORD_RE.findall(text.casefold())
        if len(token) >= 3 and token not in _GRADE_STOPWORDS
    }


def _grade_feedback(score: float, ref_terms: set[str], ans_terms: set[str]) -> str:
    if score >= 1.0:
        return "Your answer matches the reference answer."
    missing = sorted(ref_terms - ans_terms)
    missing_text = ", ".join(_plain(term, 40) for term in missing[:4])
    if score >= 0.6:
        if missing_text:
            return f"Your answer covers the main idea. Missing key terms: {missing_text}."
        return "Your answer covers the main idea of the reference answer."
    if score > 0.0:
        if missing_text:
            return (
                "Your answer covers part of the reference answer. "
                f"Missing key terms: {missing_text}."
            )
        return "Your answer covers only part of the reference answer."
    return "Your answer does not match the reference answer. Review the key idea and try again."


def _build_grade(user_text: str) -> dict[str, object]:
    sections = parse_grade_sections(user_text)
    if sections is None:
        return {
            "correct": False,
            "score": 0.0,
            "feedback": "The grading prompt was missing required sections.",
        }
    reference = sections["reference_answer"]
    learner = sections["learner_answer"]
    reference_normalized = _normalize_answer_tokens(reference)
    learner_normalized = _normalize_answer_tokens(learner)
    ref_terms = _grade_terms(reference)
    ans_terms = _grade_terms(learner)
    if learner_normalized and learner_normalized == reference_normalized:
        score = 1.0
    else:
        raw = len(ref_terms & ans_terms) / max(1, len(ref_terms))
        score = round(max(0.0, min(1.0, raw)), 2)
    correct = score >= 0.6
    feedback = _plain(_grade_feedback(score, ref_terms, ans_terms), 1000)
    return {"correct": correct, "score": score, "feedback": feedback}


# ---------------------------------------------------------------------------
# Agent policy types and state parsing for DemoProvider.complete()
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _ToolAction:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _FinalAction:
    kind: str
    answer: str
    citations: tuple[str, ...] = ()


@dataclass(slots=True)
class _Call:
    id: str
    name: str
    arguments: dict[str, Any]
    result: dict[str, Any] | None
    error: dict[str, str] | None
    turn: int
    order: int


@dataclass(slots=True)
class _RunState:
    current_user: str
    current_text: str
    repair_requested: bool = False
    calls: list[_Call] = field(default_factory=list)
    model_turns: int = 0
    tool_turns: int = 0


@dataclass(frozen=True, slots=True)
class _Intent:
    kind: str
    count: int = 5
    difficulty: str = "medium"
    minutes: int = 30
    question_id: str = ""
    answer: str = ""


def _message_text(message: Mapping[str, Any]) -> str:
    content = message.get("content")
    return content if isinstance(content, str) else ""


def _parse_tool_payload(content: object) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """Parse a tool message: canonical ``{"ok", "result"|"error"}`` or a raw dict."""

    payload: object = content
    if isinstance(content, str):
        try:
            payload = json.loads(content)
        except (TypeError, ValueError):
            return None, {"code": "internal_error", "message": "Tool result was not valid JSON."}
    if not isinstance(payload, dict):
        return None, {"code": "internal_error", "message": "Tool result was not an object."}
    if isinstance(payload.get("ok"), bool):
        if payload["ok"]:
            result = payload.get("result")
            return (result if isinstance(result, dict) else {}), None
        error = payload.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            message = error.get("message")
            return None, {
                "code": code if isinstance(code, str) and code else "tool_error",
                "message": message if isinstance(message, str) else "The tool failed.",
            }
        return None, {"code": "tool_error", "message": "The tool failed."}
    return payload, None


def _parse_state(messages: Sequence[Mapping[str, Any]]) -> _RunState:
    items = list(messages)
    user_index: int | None = None
    for index, message in enumerate(items):
        if message.get("role") != "user":
            continue
        text = _message_text(message)
        if not text.lstrip().startswith(_REPAIR_PREFIX):
            user_index = index
    current_user = _message_text(items[user_index]) if user_index is not None else ""
    state = _RunState(current_user=current_user, current_text=current_user.strip())
    if user_index is None:
        return state
    calls_by_id: dict[str, _Call] = {}
    for message in items[user_index + 1 :]:
        role = message.get("role")
        if role == "user":
            if _message_text(message).lstrip().startswith(_REPAIR_PREFIX):
                state.repair_requested = True
            continue
        if role == "assistant":
            state.model_turns += 1
            raw_calls = message.get("tool_calls")
            if not isinstance(raw_calls, list) or not raw_calls:
                continue
            state.tool_turns += 1
            for raw_call in raw_calls:
                if not isinstance(raw_call, dict):
                    continue
                call_id = raw_call.get("id")
                function = raw_call.get("function")
                if not isinstance(call_id, str) or not isinstance(function, dict):
                    continue
                name = function.get("name")
                raw_arguments = function.get("arguments")
                arguments: dict[str, Any] = {}
                if isinstance(raw_arguments, str):
                    try:
                        parsed_args = json.loads(raw_arguments)
                    except ValueError:
                        parsed_args = None
                    if isinstance(parsed_args, dict):
                        arguments = parsed_args
                elif isinstance(raw_arguments, dict):
                    arguments = raw_arguments
                call = _Call(
                    id=call_id,
                    name=name if isinstance(name, str) else "",
                    arguments=arguments,
                    result=None,
                    error=None,
                    turn=state.model_turns,
                    order=len(state.calls),
                )
                calls_by_id[call_id] = call
                state.calls.append(call)
            continue
        if role == "tool":
            call_id = message.get("tool_call_id")
            if not isinstance(call_id, str):
                continue
            call = calls_by_id.get(call_id)
            if call is None:
                continue
            result, error = _parse_tool_payload(message.get("content"))
            call.result = result
            call.error = error
    return state


def _calls_named(state: _RunState, name: str) -> list[_Call]:
    return [call for call in state.calls if call.name == name]


def _call_error(call: _Call) -> dict[str, str] | None:
    if call.error is not None:
        return call.error
    if call.result is None:
        return {"code": "internal_error", "message": "The tool did not return a result."}
    return None


def _search_results(result: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(result, Mapping):
        return []
    raw = result.get("results")
    if not isinstance(raw, list):
        return []
    results: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        chunk_id = entry.get("chunk_id")
        text = entry.get("text")
        if isinstance(chunk_id, str) and chunk_id.strip() and isinstance(text, str):
            results.append(entry)
    return results


def _sources_from_result(result: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(result, Mapping):
        return []
    raw = result.get("sources")
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw if isinstance(entry, dict)]


# ---------------------------------------------------------------------------
# Intent parsing
# ---------------------------------------------------------------------------


def _parse_count(text: str, pattern: re.Pattern[str], default: int) -> int:
    match = pattern.search(text)
    if match is None:
        match = re.search(r"\b(\d+)\b", text)
    if match is None:
        return default
    try:
        value = int(match.group(1))
    except (TypeError, ValueError):
        return default
    return max(1, min(10, value))


def _parse_difficulty(text: str) -> str:
    if _DIFFICULTY_HARD_RE.search(text):
        return "hard"
    if _DIFFICULTY_EASY_RE.search(text):
        return "easy"
    return "medium"


def _parse_minutes(text: str) -> int:
    match = _MINUTES_RE.search(text)
    if match is not None:
        try:
            minutes = int(match.group(1))
        except ValueError:
            minutes = 30
    else:
        hours = _HOURS_RE.search(text)
        if hours is None:
            minutes = 30
        else:
            try:
                minutes = int(hours.group(1)) * 60
            except ValueError:
                minutes = 30
    return max(10, min(180, minutes))


def _is_note_intent(text: str) -> bool:
    if _NOTE_DIRECT_RE.match(text):
        return True
    if _NOTE_NOUN_RE.search(text) and _NOTE_VERB_RE.search(text):
        return True
    if _SUMMARY_RE.search(text) and not _HOWTO_RE.search(text):
        return True
    return False


def _is_source_intent(text: str) -> bool:
    has_source_noun = bool(_SOURCE_NOUN_RE.search(text))
    has_uuid = bool(_UUID_RE.search(text))
    list_like = bool(_SOURCE_LIST_RE.search(text))
    read_like = bool(_SOURCE_READ_RE.search(text))
    if _SOURCE_ONLY_RE.match(text) or list_like:
        return True
    if has_source_noun and read_like:
        return True
    if has_uuid and (read_like or has_source_noun):
        return True
    return False


def _detect_intent(message: str) -> _Intent:
    text = " ".join(message.split())
    lowered = text.lower()
    grade_match = _GRADE_COMMAND_RE.match(message)
    if grade_match is not None:
        return _Intent("grade", question_id=grade_match.group(1), answer=grade_match.group(2))
    has_create = bool(_CREATE_VERB_RE.search(text))
    question_like = (
        bool(_QUESTION_START_RE.match(text))
        and not has_create
        and not _COMMAND_HINT_RE.search(text)
    )
    how_many = bool(_HOW_MANY_RE.search(text))
    if how_many and not has_create and _STATS_NOUN_RE.search(text):
        return _Intent("progress")
    progress_like = bool(_PROGRESS_RE.search(text))
    progress_explicit = bool(_PROGRESS_EXPLICIT_RE.search(text))
    if progress_like and (not question_like or progress_explicit):
        return _Intent("progress")
    quiz_requested = bool(_QUIZ_NOUN_RE.search(text)) or any(
        phrase in lowered for phrase in _QUIZ_PHRASES
    )
    if quiz_requested and not question_like:
        return _Intent(
            "quiz",
            count=_parse_count(text, _QUIZ_COUNT_RE, 5),
            difficulty=_parse_difficulty(text),
        )
    review_like = bool(_REVIEW_RE.search(text)) or bool(_CARD_DUE_RE.search(text))
    review_explicit = bool(_PLAN_EXPLICIT_RE.search(text))
    review_requested = review_like and (not question_like or review_explicit)
    flashcard_requested = bool(_FLASHCARD_NOUN_RE.search(text)) and not question_like
    if flashcard_requested and (has_create or not review_requested):
        return _Intent("flashcards", count=_parse_count(text, _FLASHCARD_COUNT_RE, 5))
    if review_requested:
        return _Intent("review", minutes=_parse_minutes(text))
    if _is_note_intent(text):
        return _Intent("note")
    if _is_source_intent(text):
        return _Intent("sources")
    return _Intent("question")


# ---------------------------------------------------------------------------
# Agent decisions (one tool call or final JSON per model turn)
# ---------------------------------------------------------------------------


def _final(kind: str, answer: str, citations: Sequence[str] = ()) -> _FinalAction:
    return _FinalAction(kind=kind, answer=answer, citations=tuple(citations))


def _insufficient(answer: str = REFUSAL_MESSAGE) -> _FinalAction:
    return _FinalAction(kind="insufficient_evidence", answer=answer, citations=())


def _study_status(answer: str) -> _FinalAction:
    return _FinalAction(kind="study_status", answer=answer, citations=())


def _decide_grade(
    state: _RunState,
    intent: _Intent,
    *,
    allow_tools: bool,
    repair: bool,
    indonesian: bool,
) -> _ToolAction | _FinalAction:
    calls = _calls_named(state, "grade_answer")
    if calls:
        call = calls[-1]
        error = _call_error(call)
        if error is not None:
            code = error.get("code", "")
            if code == "not_found":
                text = _bilingual(
                    state.current_text,
                    indonesian="Saya tidak menemukan soal itu di notebook ini, "
                    "jadi jawaban belum dinilai.",
                    english="I could not find that question in this notebook, "
                    "so the answer was not graded.",
                )
            elif code == "permission_denied":
                text = _bilingual(
                    state.current_text,
                    indonesian="Saya hanya bisa menilai jawaban yang kamu tulis sendiri "
                    "di percakapan ini.",
                    english="I can only grade an answer that you wrote yourself "
                    "in this conversation.",
                )
            else:
                text = _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa menilai jawaban itu sekarang. Silakan coba lagi.",
                    english="I could not grade that answer right now. Please try again.",
                )
            return _insufficient(_plain(text))
        result = call.result or {}
        score = _as_float(result.get("score"))
        score_text = "0" if score is None else _format_score(score)
        feedback = _plain(result.get("feedback") or "", 1000)
        if indonesian:
            answer = f"Tercatat. Skor: {score_text}."
        else:
            answer = f"Recorded. Score: {score_text}."
        if feedback:
            answer += f" {feedback}"
        before = _as_float(result.get("mastery_before"))
        after = _as_float(result.get("mastery_after"))
        if before is not None and after is not None and abs(after - before) > 1e-9:
            if indonesian:
                answer += f" Penguasaan konsep: {before:.2f} → {after:.2f}."
            else:
                answer += f" Concept mastery: {before:.2f} → {after:.2f}."
        chunk_id = _first_evidence_id(result.get("evidence_chunk_ids"))
        marker = "" if repair else _cite_marker(chunk_id)
        citations = () if repair or not chunk_id else (chunk_id,)
        return _final("study_action", _plain(answer) + marker, citations)
    if not allow_tools:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa menilai jawaban itu sekarang. Silakan coba lagi.",
                    english="I could not grade that answer right now. Please try again.",
                )
            )
        )
    return _ToolAction("grade_answer", {"question_id": intent.question_id, "answer": intent.answer})


def _final_quiz(state: _RunState, call: _Call, *, repair: bool, indonesian: bool) -> _FinalAction:
    error = _call_error(call)
    if error is not None:
        if error.get("code") == "not_ready":
            text = _bilingual(
                state.current_text,
                indonesian="Saya tidak bisa membuat kuis karena belum ada teks sumber yang siap "
                "di notebook ini. Tambahkan atau proses ulang sumber dulu.",
                english="I could not create the quiz because this notebook has no ready "
                "source text yet. Add or re-ingest a source first.",
            )
        else:
            text = _bilingual(
                state.current_text,
                indonesian="Saya tidak bisa membuat kuis sekarang. Silakan coba lagi.",
                english="I could not create the quiz right now. Please try again.",
            )
        return _insufficient(_plain(text))
    result = call.result or {}
    quiz_id = _plain(result.get("quiz_id") or "", 80)
    title = _plain(result.get("title") or ("Kuis" if indonesian else "Quiz"), 120)
    questions = result.get("questions")
    count = _as_int(result.get("question_count"), 0)
    chunk_id = ""
    if isinstance(questions, list):
        if count <= 0:
            count = len(questions)
        for question in questions:
            if isinstance(question, dict):
                chunk_id = _first_evidence_id(question.get("evidence_chunk_ids"))
                if chunk_id:
                    break
    id_part = f" (id {quiz_id})" if quiz_id else ""
    if indonesian:
        answer = (
            f'Kuis "{title}" dengan {count} soal sudah dibuat{id_part}. '
            "Buka tab Kuis untuk mengerjakannya."
        )
    else:
        answer = (
            f'I created the quiz "{title}" with {count} questions{id_part}. '
            "Open the Quizzes tab to take it."
        )
    marker = "" if repair else _cite_marker(chunk_id)
    citations = () if repair or not chunk_id else (chunk_id,)
    return _final("study_action", _plain(answer) + marker, citations)


def _decide_quiz(
    state: _RunState,
    intent: _Intent,
    *,
    allow_tools: bool,
    repair: bool,
    indonesian: bool,
) -> _ToolAction | _FinalAction:
    quiz_calls = _calls_named(state, "create_quiz")
    if quiz_calls:
        return _final_quiz(state, quiz_calls[-1], repair=repair, indonesian=indonesian)
    list_calls = _calls_named(state, "list_sources")
    if list_calls:
        list_call = list_calls[-1]
        error = _call_error(list_call)
        if error is not None:
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa memeriksa sumber notebook sekarang, "
                        "jadi kuis belum dibuat. Silakan coba lagi.",
                        english="I could not check this notebook's sources right now, "
                        "so no quiz was created. Please try again.",
                    )
                )
            )
        if not _sources_from_result(list_call.result):
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa membuat kuis karena notebook ini belum punya "
                        "sumber yang siap. Tambahkan sumber dengan teks yang bisa dibaca dulu.",
                        english="I could not create the quiz because this notebook has no ready "
                        "sources yet. Add a source with readable text first.",
                    )
                )
            )
        if not allow_tools:
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa membuat kuis sekarang. Silakan coba lagi.",
                        english="I could not create the quiz right now. Please try again.",
                    )
                )
            )
        return _ToolAction(
            "create_quiz",
            {"question_count": intent.count, "difficulty": intent.difficulty},
        )
    if not allow_tools:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa membuat kuis sekarang. Silakan coba lagi.",
                    english="I could not create the quiz right now. Please try again.",
                )
            )
        )
    return _ToolAction("list_sources", {})


def _final_flashcards(
    state: _RunState, call: _Call, *, repair: bool, indonesian: bool
) -> _FinalAction:
    error = _call_error(call)
    if error is not None:
        if error.get("code") == "not_ready":
            text = _bilingual(
                state.current_text,
                indonesian="Saya tidak bisa membuat kartu belajar karena belum ada teks sumber "
                "yang siap di notebook ini. Tambahkan atau proses ulang sumber dulu.",
                english="I could not create the flashcards because this notebook has no ready "
                "source text yet. Add or re-ingest a source first.",
            )
        else:
            text = _bilingual(
                state.current_text,
                indonesian="Saya tidak bisa membuat kartu belajar sekarang. Silakan coba lagi.",
                english="I could not create the flashcards right now. Please try again.",
            )
        return _insufficient(_plain(text))
    result = call.result or {}
    count = _as_int(result.get("count"), 0)
    cards = result.get("cards_preview")
    chunk_id = ""
    if isinstance(cards, list):
        if count <= 0:
            count = len(cards)
        for card in cards:
            if isinstance(card, dict):
                chunk_id = _first_evidence_id(card.get("evidence_chunk_ids"))
                if chunk_id:
                    break
    first_id = ""
    raw_ids = result.get("flashcard_ids")
    if isinstance(raw_ids, list):
        first_id = next((str(item) for item in raw_ids if isinstance(item, str) and item), "")
    first_id = _plain(first_id, 80)
    id_part = f" (id {first_id})" if first_id else ""
    if indonesian:
        answer = (
            f"{count} kartu belajar sudah dibuat{id_part}. Buka tab Review untuk mulai mengulas."
        )
    else:
        answer = f"I created {count} flashcards{id_part}. Open the Review tab to start reviewing."
    marker = "" if repair else _cite_marker(chunk_id)
    citations = () if repair or not chunk_id else (chunk_id,)
    return _final("study_action", _plain(answer) + marker, citations)


def _decide_flashcards(
    state: _RunState,
    intent: _Intent,
    *,
    allow_tools: bool,
    repair: bool,
    indonesian: bool,
) -> _ToolAction | _FinalAction:
    card_calls = _calls_named(state, "create_flashcards")
    if card_calls:
        return _final_flashcards(state, card_calls[-1], repair=repair, indonesian=indonesian)
    list_calls = _calls_named(state, "list_sources")
    if list_calls:
        list_call = list_calls[-1]
        error = _call_error(list_call)
        if error is not None:
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa memeriksa sumber notebook sekarang, "
                        "jadi kartu belajar belum dibuat. Silakan coba lagi.",
                        english="I could not check this notebook's sources right now, "
                        "so no flashcards were created. Please try again.",
                    )
                )
            )
        if not _sources_from_result(list_call.result):
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa membuat kartu belajar karena notebook ini "
                        "belum punya sumber yang siap. Tambahkan sumber dengan teks yang bisa "
                        "dibaca dulu.",
                        english="I could not create the flashcards because this notebook has no "
                        "ready sources yet. Add a source with readable text first.",
                    )
                )
            )
        if not allow_tools:
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa membuat kartu belajar sekarang. "
                        "Silakan coba lagi.",
                        english="I could not create the flashcards right now. Please try again.",
                    )
                )
            )
        return _ToolAction("create_flashcards", {"count": intent.count})
    if not allow_tools:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa membuat kartu belajar sekarang. Silakan coba lagi.",
                    english="I could not create the flashcards right now. Please try again.",
                )
            )
        )
    return _ToolAction("list_sources", {})


def _final_plan(state: _RunState, call: _Call, *, indonesian: bool) -> _FinalAction:
    error = _call_error(call)
    if error is not None:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa menyusun rencana sekarang. Silakan coba lagi.",
                    english="I could not build a study plan right now. Please try again.",
                )
            )
        )
    result = call.result or {}
    minutes = _as_int(result.get("minutes"), 0)
    raw_steps = result.get("steps")
    steps = (
        [step for step in raw_steps if isinstance(step, dict)]
        if isinstance(raw_steps, list)
        else []
    )
    lines: list[str] = []
    if indonesian:
        lines.append(
            f"Berikut rencana belajar {minutes} menit:" if minutes else "Berikut rencana belajar:"
        )
    else:
        lines.append(
            f"Here is a {minutes}-minute study plan:" if minutes else "Here is a study plan:"
        )
    total = 0
    for step in steps:
        title = _plain(step.get("title") or step.get("kind") or "Study step", 120)
        step_minutes = _as_int(step.get("minutes"), 0)
        total += step_minutes
        reason = _plain(step.get("reason") or "", 240)
        line = f"- {title} ({step_minutes} min)"
        if reason:
            line += f": {reason}"
        lines.append(line)
    if not steps:
        lines.append(
            "- Belum ada langkah yang disarankan. Tambahkan sumber atau buat kuis dulu."
            if indonesian
            else "- No steps were suggested yet. Add sources or generate a quiz first."
        )
    if indonesian:
        lines.append(f"Total: {total} menit.")
    else:
        lines.append(f"Total planned: {total} minutes.")
    return _study_status(_sanitize_multiline("\n".join(lines)))


def _decide_review(
    state: _RunState, intent: _Intent, *, allow_tools: bool, indonesian: bool
) -> _ToolAction | _FinalAction:
    plan_calls = _calls_named(state, "plan_study_session")
    if plan_calls:
        return _final_plan(state, plan_calls[-1], indonesian=indonesian)
    progress_calls = _calls_named(state, "get_progress")
    if not progress_calls:
        if not allow_tools:
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa menyusun rencana belajar sekarang. "
                        "Silakan coba lagi.",
                        english="I could not build a study plan right now. Please try again.",
                    )
                )
            )
        return _ToolAction("get_progress", {})
    if not allow_tools:
        if _call_error(progress_calls[-1]) is None:
            return _final_progress(state, progress_calls[-1], indonesian=indonesian)
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa menyusun rencana belajar sekarang. "
                    "Silakan coba lagi.",
                    english="I could not build a study plan right now. Please try again.",
                )
            )
        )
    return _ToolAction("plan_study_session", {"minutes": intent.minutes})


def _final_progress(state: _RunState, call: _Call, *, indonesian: bool) -> _FinalAction:
    error = _call_error(call)
    if error is not None:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa membaca progresmu sekarang. Silakan coba lagi.",
                    english="I could not read your progress right now. Please try again.",
                )
            )
        )
    result = call.result or {}
    due_cards = _as_int(result.get("due_cards"), 0)
    total_cards = _as_int(result.get("total_cards"), 0)
    quiz_count = _as_int(result.get("quiz_count"), 0)
    attempt_count = _as_int(result.get("attempt_count"), 0)
    correct_count = _as_int(result.get("correct_count"), 0)
    accuracy = result.get("accuracy")
    raw_concepts = result.get("concepts")
    concepts = (
        [entry for entry in raw_concepts if isinstance(entry, dict)]
        if isinstance(raw_concepts, list)
        else []
    )
    attempted = [entry for entry in concepts if _as_int(entry.get("attempt_count"), 0) > 0]
    if attempted:
        weakest = sorted(
            attempted,
            key=lambda entry: (
                _as_float(entry.get("mastery")) or 0.0,
                -_as_int(entry.get("attempt_count"), 0),
            ),
        )[:3]
        weak_label = "Konsep yang perlu diulang" if indonesian else "Concepts to review"
    elif concepts:
        weakest = sorted(
            concepts,
            key=lambda entry: (
                _as_float(entry.get("mastery")) or 0.0,
                -_as_int(entry.get("attempt_count"), 0),
            ),
        )[:3]
        weak_label = "Konsep yang belum dikuasai" if indonesian else "Concepts not yet mastered"
    else:
        weakest = []
        weak_label = ""
    lines: list[str] = []
    if indonesian:
        first = (
            f"Ringkasan belajar: {due_cards} dari {total_cards} kartu jatuh tempo; "
            f"{quiz_count} kuis; {attempt_count} percobaan."
        )
        if attempt_count > 0:
            accuracy_text = (
                _percent_text(accuracy)
                if accuracy is not None
                else _percent_text(correct_count / attempt_count)
            )
            first += f" {correct_count} benar (akurasi {accuracy_text})."
        else:
            first += " Belum ada percobaan, jadi akurasi belum dinilai."
        lines.append(first)
        if weakest:
            parts = []
            for entry in weakest:
                name = _plain(entry.get("name") or "Konsep", 80)
                mastery = _percent_text(entry.get("mastery"))
                correct = _as_int(entry.get("correct_count"), 0)
                total = _as_int(entry.get("attempt_count"), 0)
                parts.append(f"{name} (penguasaan {mastery}, {correct}/{total} benar)")
            lines.append(f"{weak_label}: " + "; ".join(parts) + ".")
        elif concepts:
            lines.append(
                "Belum ada data penguasaan konsep. Kerjakan kuis untuk mulai mengisi mastery."
            )
        else:
            lines.append("Belum ada konsep yang tercatat. Buat kuis untuk mulai belajar.")
    else:
        first = (
            f"Progress summary: {due_cards} of {total_cards} flashcards are due; "
            f"{quiz_count} quizzes; {attempt_count} attempts."
        )
        if attempt_count > 0:
            accuracy_text = (
                _percent_text(accuracy)
                if accuracy is not None
                else _percent_text(correct_count / attempt_count)
            )
            first += f" {correct_count} correct (accuracy {accuracy_text})."
        else:
            first += " No attempts yet, so accuracy is not assessed."
        lines.append(first)
        if weakest:
            parts = []
            for entry in weakest:
                name = _plain(entry.get("name") or "Concept", 80)
                mastery = _percent_text(entry.get("mastery"))
                correct = _as_int(entry.get("correct_count"), 0)
                total = _as_int(entry.get("attempt_count"), 0)
                parts.append(f"{name} (mastery {mastery}, {correct}/{total} correct)")
            lines.append(f"{weak_label}: " + "; ".join(parts) + ".")
        elif concepts:
            lines.append("No concept mastery data yet. Take a quiz to start recording mastery.")
        else:
            lines.append("No concepts recorded yet. Create a quiz to start studying.")
    return _study_status(_sanitize_multiline("\n".join(lines)))


def _decide_progress(
    state: _RunState, *, allow_tools: bool, indonesian: bool
) -> _ToolAction | _FinalAction:
    calls = _calls_named(state, "get_progress")
    if calls:
        return _final_progress(state, calls[-1], indonesian=indonesian)
    if not allow_tools:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa membaca progresmu sekarang. Silakan coba lagi.",
                    english="I could not read your progress right now. Please try again.",
                )
            )
        )
    return _ToolAction("get_progress", {})


def _build_note_text(
    results: Sequence[Mapping[str, Any]], *, indonesian: bool
) -> tuple[str, list[str]]:
    """Markdown synthesis of top safe snippets; cites ``[chunk_id]`` inline."""

    header = "# Catatan belajar" if indonesian else "# Study note"
    lines: list[str] = [header, ""]
    evidence_ids: list[str] = []
    seen_sentences: set[str] = set()
    size = len(header) + 2
    for result in results:
        chunk_id = str(result.get("chunk_id") or "").strip()
        text = result.get("text")
        if not chunk_id or not isinstance(text, str):
            continue
        snippets: list[str] = []
        for sentence in _sentences(text):
            if not _is_unsafe_text(sentence):
                key = sentence.casefold()
                if key in seen_sentences:
                    continue
                cleaned = _plain(sentence, 360)
                if len(cleaned) < 16:
                    continue
                seen_sentences.add(key)
                snippets.append(cleaned)
                if len(snippets) >= 2:
                    break
        if not snippets:
            continue
        added_lines = [f"- {snippet} [{chunk_id}]" for snippet in snippets]
        added_size = sum(len(line) + 1 for line in added_lines)
        if len(lines) > 2 and size + added_size > MAX_NOTE_CHARS - 100:
            break
        lines.extend(added_lines)
        size += added_size
        if chunk_id not in evidence_ids:
            evidence_ids.append(chunk_id)
        if len(evidence_ids) >= 4 or len(lines) >= 10:
            break
    if len(evidence_ids) == 0:
        return "", []
    text_out = "\n".join(lines).strip()
    if len(text_out) > MAX_NOTE_CHARS:
        text_out = text_out[: MAX_NOTE_CHARS - 1].rstrip() + "…"
    return text_out, evidence_ids


def _final_note(
    state: _RunState,
    call: _Call,
    arguments: Mapping[str, Any],
    *,
    repair: bool,
    indonesian: bool,
) -> _FinalAction:
    error = _call_error(call)
    if error is not None:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa menyimpan catatan sekarang. Silakan coba lagi.",
                    english="I could not save that note right now. Please try again.",
                )
            )
        )
    result = call.result or {}
    note_id = _plain(result.get("note_id") or "", 80)
    chunk_id = _first_evidence_id(result.get("citations"))
    if not chunk_id:
        chunk_id = _first_evidence_id(arguments.get("evidence_chunk_ids"))
    marker = "" if repair else _cite_marker(chunk_id)
    citations = () if repair or not chunk_id else (chunk_id,)
    id_part = f" (id {note_id})" if note_id else ""
    if indonesian:
        answer = f"Catatan sudah disimpan{id_part}."
    else:
        answer = f"I saved a note to this notebook{id_part}."
    return _final("study_action", _plain(answer) + marker, citations)


def _decide_note(
    state: _RunState, *, allow_tools: bool, repair: bool, indonesian: bool
) -> _ToolAction | _FinalAction:
    note_calls = _calls_named(state, "write_note")
    if note_calls:
        call = note_calls[-1]
        return _final_note(state, call, call.arguments, repair=repair, indonesian=indonesian)
    search_calls = _calls_named(state, "search_sources")
    if search_calls:
        search_call = search_calls[-1]
        error = _call_error(search_call)
        if error is not None:
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa mencari di sumber notebook untuk menulis "
                        "catatan sekarang. Silakan coba lagi.",
                        english="I could not search this notebook's sources to write a note "
                        "right now. Please try again.",
                    )
                )
            )
        results = _search_results(search_call.result)
        note_text, evidence_ids = _build_note_text(results, indonesian=indonesian)
        if not note_text or not evidence_ids:
            return _insufficient(REFUSAL_MESSAGE)
        if not allow_tools:
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa menyimpan catatan sekarang. Silakan coba lagi.",
                        english="I could not save that note right now. Please try again.",
                    )
                )
            )
        return _ToolAction("write_note", {"text": note_text, "evidence_chunk_ids": evidence_ids})
    if not allow_tools:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa menyimpan catatan sekarang. Silakan coba lagi.",
                    english="I could not save that note right now. Please try again.",
                )
            )
        )
    query = state.current_text[:MAX_SEARCH_QUERY_CHARS].strip()
    return _ToolAction("search_sources", {"query": query, "k": 4})


def _final_read(state: _RunState, call: _Call, *, repair: bool) -> _FinalAction:
    error = _call_error(call)
    if error is not None:
        if error.get("code") == "not_found":
            text = _bilingual(
                state.current_text,
                indonesian="Saya tidak menemukan sumber itu di notebook ini.",
                english="I could not find that source in this notebook.",
            )
        else:
            text = _bilingual(
                state.current_text,
                indonesian="Saya tidak bisa membaca sumber itu. Silakan coba lagi.",
                english="I could not read that source right now. Please try again.",
            )
        return _insufficient(_plain(text))
    result = call.result or {}
    raw_items = result.get("items")
    items = (
        [item for item in raw_items if isinstance(item, dict)]
        if isinstance(raw_items, list)
        else []
    )
    pieces: list[str] = []
    citations: list[str] = []
    limit = 1 if repair else 2
    for item in items:
        chunk_id = str(item.get("chunk_id") or "").strip()
        text = item.get("text")
        if not chunk_id or not isinstance(text, str):
            continue
        sentence = next(
            (candidate for candidate in _sentences(text) if not _is_unsafe_text(candidate)),
            "",
        )
        if not sentence:
            continue
        clean = _plain(sentence, 600)
        if not clean.endswith((".", "!", "?")):
            clean += "."
        pieces.append(clean + _cite_marker(chunk_id))
        if chunk_id not in citations:
            citations.append(chunk_id)
        if len(pieces) >= limit:
            break
    if not pieces or not citations:
        return _insufficient(REFUSAL_MESSAGE)
    return _final("grounded_answer", " ".join(pieces), citations)


def _final_sources_list(state: _RunState, call: _Call, *, indonesian: bool) -> _FinalAction:
    error = _call_error(call)
    if error is not None:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa menampilkan sumber sekarang. Silakan coba lagi.",
                    english="I could not list the notebook's sources right now. Please try again.",
                )
            )
        )
    sources = _sources_from_result(call.result)
    if indonesian:
        if not sources:
            text = "Belum ada sumber di notebook ini. Tambahkan sumber di tab Library."
        else:
            lines = [f"Notebook ini punya {len(sources)} sumber:"]
            for source in sources[:10]:
                title = _plain(_strip_html(str(source.get("title") or "Tanpa judul")), 120)
                kind = _plain(_strip_html(str(source.get("kind") or "sumber")), 40)
                status = _plain(_strip_html(str(source.get("status") or "unknown")), 40)
                chunks = _as_int(source.get("chunk_count"), 0)
                lines.append(f"- {title} ({kind}, {status}, {chunks} potongan)")
            if len(sources) > 10:
                lines.append(f"- ... dan {len(sources) - 10} sumber lainnya")
            text = "\n".join(lines)
    else:
        if not sources:
            text = "This notebook has no sources yet. Add one in the Library tab."
        else:
            lines = [f"This notebook has {len(sources)} source(s):"]
            for source in sources[:10]:
                title = _plain(_strip_html(str(source.get("title") or "Untitled")), 120)
                kind = _plain(_strip_html(str(source.get("kind") or "source")), 40)
                status = _plain(_strip_html(str(source.get("status") or "unknown")), 40)
                chunks = _as_int(source.get("chunk_count"), 0)
                lines.append(f"- {title} ({kind}, {status}, {chunks} chunks)")
            if len(sources) > 10:
                lines.append(f"- ... and {len(sources) - 10} more sources")
            text = "\n".join(lines)
    return _study_status(_sanitize_multiline(text))


def _decide_sources(
    state: _RunState, *, allow_tools: bool, repair: bool
) -> _ToolAction | _FinalAction:
    read_calls = _calls_named(state, "read_source")
    if read_calls:
        return _final_read(state, read_calls[-1], repair=repair)
    target_uuid = _extract_uuid(state.current_text)
    indonesian = _is_indonesian(state.current_text)
    if target_uuid:
        if not allow_tools:
            return _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Saya tidak bisa membaca sumber itu. Silakan coba lagi.",
                        english="I could not read that source right now. Please try again.",
                    )
                )
            )
        return _ToolAction("read_source", {"source_id": target_uuid, "limit": 4})
    list_calls = _calls_named(state, "list_sources")
    if list_calls:
        return _final_sources_list(state, list_calls[-1], indonesian=indonesian)
    if not allow_tools:
        return _insufficient(
            _plain(
                _bilingual(
                    state.current_text,
                    indonesian="Saya tidak bisa menampilkan sumber sekarang. Silakan coba lagi.",
                    english="I could not list the notebook's sources right now. Please try again.",
                )
            )
        )
    return _ToolAction("list_sources", {})


def _build_grounded_final(
    query_terms: set[str],
    results: Sequence[Mapping[str, Any]],
    *,
    repair: bool,
) -> _FinalAction:
    """Extractive grounded answer over search results, gated by M1 relevance."""

    if not results or not query_terms:
        return _insufficient(REFUSAL_MESSAGE)
    # (score, matched_count, order, chunk_id, sentence)
    candidates: list[tuple[float, int, int, str, str]] = []
    order = 0
    for result in results:
        chunk_id = str(result.get("chunk_id") or "").strip()
        text = result.get("text")
        if not chunk_id or not isinstance(text, str):
            continue
        for sentence in _sentences(text):
            if not _is_unsafe_text(sentence):
                tokens = set(_content_terms(sentence))
                matched = query_terms & tokens
                if matched:
                    coverage = len(matched) / len(query_terms)
                    score = len(matched) + 0.5 * coverage
                    candidates.append((score, len(matched), order, chunk_id, sentence))
            order += 1
    if not candidates:
        return _insufficient(REFUSAL_MESSAGE)
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
    best = candidates[0]
    best_matched = best[1]
    best_coverage = best_matched / len(query_terms)
    if len(query_terms) == 1:
        acceptable = best_matched >= 1
    else:
        acceptable = best_matched >= 2 and best_coverage >= 0.34
    if not acceptable:
        return _insufficient(REFUSAL_MESSAGE)
    selected = [best]
    if not repair:
        for candidate in candidates[1:]:
            if candidate[3] != best[3] and candidate[0] >= best[0] * 0.75 and len(selected) < 2:
                selected.append(candidate)
                break
        selected.sort(key=lambda item: item[2])
    pieces: list[str] = []
    citations: list[str] = []
    for _score, _matched, _order, chunk_id, sentence in selected:
        clean = _plain(sentence, 700)
        if not clean:
            continue
        if not clean.rstrip("\"'").endswith((".", "!", "?")):
            clean += "."
        pieces.append(clean + _cite_marker(chunk_id))
        if chunk_id not in citations:
            citations.append(chunk_id)
    if not pieces or not citations:
        return _insufficient(REFUSAL_MESSAGE)
    return _final("grounded_answer", " ".join(pieces), citations)


def _decide_question(
    state: _RunState, *, allow_tools: bool, repair: bool, indonesian: bool
) -> _ToolAction | _FinalAction:
    message = state.current_text
    query_terms = set(_content_terms(message))
    search_calls = _calls_named(state, "search_sources")
    if not search_calls:
        if not query_terms:
            return _insufficient(REFUSAL_MESSAGE)
        if not allow_tools:
            return _insufficient(REFUSAL_MESSAGE)
        return _ToolAction("search_sources", {"query": message[:MAX_SEARCH_QUERY_CHARS], "k": 6})
    call = search_calls[-1]
    error = _call_error(call)
    if error is not None:
        text = _bilingual(
            state.current_text,
            indonesian="Saya tidak bisa mencari di sumber notebook sekarang. Silakan coba lagi.",
            english="I could not search this notebook's sources right now. Please try again.",
        )
        return _insufficient(_plain(text))
    results = _search_results(call.result)
    return _build_grounded_final(query_terms, results, repair=repair)


def _decide(state: _RunState, allow_tools: bool) -> _ToolAction | _FinalAction:
    message = state.current_text
    if not message:
        return _insufficient("I need a question or request to work on.")
    if _is_unsafe_text(message):
        return _insufficient(REFUSAL_MESSAGE)
    intent = _detect_intent(message)
    repair = state.repair_requested
    indonesian = _is_indonesian(message)
    if intent.kind == "grade":
        return _decide_grade(
            state, intent, allow_tools=allow_tools, repair=repair, indonesian=indonesian
        )
    if intent.kind == "quiz":
        return _decide_quiz(
            state, intent, allow_tools=allow_tools, repair=repair, indonesian=indonesian
        )
    if intent.kind == "flashcards":
        return _decide_flashcards(
            state, intent, allow_tools=allow_tools, repair=repair, indonesian=indonesian
        )
    if intent.kind == "progress":
        return _decide_progress(state, allow_tools=allow_tools, indonesian=indonesian)
    if intent.kind == "review":
        return _decide_review(state, intent, allow_tools=allow_tools, indonesian=indonesian)
    if intent.kind == "note":
        return _decide_note(state, allow_tools=allow_tools, repair=repair, indonesian=indonesian)
    if intent.kind == "sources":
        return _decide_sources(state, allow_tools=allow_tools, repair=repair)
    return _decide_question(state, allow_tools=allow_tools, repair=repair, indonesian=indonesian)


def _estimate_tokens(messages: Sequence[Mapping[str, Any]]) -> int:
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += len(_all_terms(content))
        raw_calls = message.get("tool_calls")
        if isinstance(raw_calls, list):
            for raw in raw_calls:
                if not isinstance(raw, dict):
                    continue
                function = raw.get("function")
                if not isinstance(function, dict):
                    continue
                name = function.get("name")
                arguments = function.get("arguments")
                if isinstance(name, str):
                    total += len(_all_terms(name))
                if isinstance(arguments, str):
                    total += len(_all_terms(arguments))
    return total


def _cap_answer(text: str, limit: int = MAX_AGENT_ANSWER_CHARS) -> str:
    answer = text.strip()
    if len(answer) > limit:
        answer = answer[: limit - 1].rstrip() + "…"
    return answer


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
        parsed = self._respond(messages)
        content = json.dumps(parsed, ensure_ascii=False)
        prompt_words = sum(len(_all_terms(message.content)) for message in messages)
        answer = parsed.get("answer")
        completion_source = answer if isinstance(answer, str) else content
        completion_words = len(_all_terms(completion_source))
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

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[ToolDefinition],
        *,
        max_output_tokens: int | None = None,
    ) -> ModelTurn:
        """One deterministic study-agent turn (tool call or final JSON)."""

        del max_output_tokens  # demo outputs are always short
        state = _parse_state(messages)
        available = {tool.name for tool in tools if getattr(tool, "name", None)}
        has_data = any(call.result is not None or call.error is not None for call in state.calls)
        allow_tools = (not state.repair_requested or not has_data) and state.tool_turns < 3
        action = _decide(state, allow_tools)
        if isinstance(action, _ToolAction) and action.name not in available:
            action = _insufficient(
                _plain(
                    _bilingual(
                        state.current_text,
                        indonesian="Asisten belajar sedang tidak tersedia. Silakan coba lagi.",
                        english="The study assistant is unavailable right now. Please try again.",
                    )
                )
            )
        if isinstance(action, _ToolAction):
            turn_number = state.model_turns + 1
            arguments = json.dumps(action.arguments, ensure_ascii=False)
            tool_calls: tuple[ToolCallRequest, ...] = (
                ToolCallRequest(
                    id=f"call_demo_{turn_number}_1",
                    name=action.name,
                    arguments=arguments,
                ),
            )
            return ModelTurn(
                content=None,
                tool_calls=tool_calls,
                model=AGENT_MODEL,
                usage={
                    "input_tokens": _estimate_tokens(messages),
                    "output_tokens": len(_all_terms(f"{action.name} {arguments}")),
                },
                latency_ms=AGENT_LATENCY_MS,
                finish_reason="tool_calls",
            )
        content = json.dumps(
            {
                "kind": action.kind,
                "answer": _cap_answer(action.answer),
                "citations": list(action.citations),
            },
            ensure_ascii=False,
        )
        return ModelTurn(
            content=content,
            tool_calls=(),
            model=AGENT_MODEL,
            usage={
                "input_tokens": _estimate_tokens(messages),
                "output_tokens": len(_all_terms(content)),
            },
            latency_ms=AGENT_LATENCY_MS,
            finish_reason="stop",
        )

    def _respond(self, messages: Sequence[ChatMessage]) -> dict[str, object]:
        last_user: str | None = None
        for message in messages:
            if message.role == "user":
                last_user = message.content
        if last_user is not None:
            task = parse_task_marker(last_user)
            if task == "GENERATE_QUIZ":
                return _build_quiz(last_user)
            if task == "GENERATE_FLASHCARDS":
                return _build_flashcards(last_user)
            if task == "GRADE_SHORT_ANSWER":
                return _build_grade(last_user)
        return self._answer(messages)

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
