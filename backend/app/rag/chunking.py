"""Structure-aware markdown chunking with an opt-in fixed-window strategy.

Default ``strategy="structure"`` (M1 behaviour, unchanged): headings (levels
1-4, outside code fences) define sections. Each chunk carries its heading path,
and long sections are split on paragraph then sentence boundaries with a small
character overlap. Sizes are tracked in characters; roughly 4 characters per
token keeps chunks inside the 400-800 token range.

``strategy="fixed"`` (M3 experiment E1) is a plain fixed-size character window
with overlap and no heading parsing: chunks carry ``heading=None``. It exists so
the evaluation harness can compare chunking strategies one variable at a time;
the default path never uses it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.rag.text import normalize_text

CHUNKER_VERSION = "markdown-char-v1"
MAX_CHUNK_CHARS = 3000
OVERLAP_CHARS = 200
FIXED_MAX_CHUNK_CHARS = 1200
FIXED_OVERLAP_CHARS = 200
VALID_STRATEGIES = ("structure", "fixed")

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    ordinal: int
    heading: str | None
    text: str


@dataclass(frozen=True, slots=True)
class ChunkerConfig:
    """Chunking strategy and sizes; defaults reproduce M1 structure chunking."""

    strategy: str = "structure"
    max_chars: int = MAX_CHUNK_CHARS
    overlap_chars: int = OVERLAP_CHARS

    def validate(self) -> ChunkerConfig:
        if self.strategy not in VALID_STRATEGIES:
            raise ValueError(
                f"Unsupported chunking strategy: {self.strategy!r}; "
                f"expected one of {VALID_STRATEGIES}."
            )
        if (
            not isinstance(self.max_chars, int)
            or isinstance(self.max_chars, bool)
            or self.max_chars < 500
        ):
            raise ValueError("max_chars must be an integer >= 500.")
        if (
            not isinstance(self.overlap_chars, int)
            or isinstance(self.overlap_chars, bool)
            or self.overlap_chars < 0
            or self.overlap_chars >= self.max_chars
        ):
            raise ValueError("overlap_chars must be an integer between 0 and max_chars - 1.")
        return self

    @property
    def version(self) -> str:
        """Report/ingest version string; default structure keeps the M1 constant."""
        if (
            self.strategy == "structure"
            and self.max_chars == MAX_CHUNK_CHARS
            and self.overlap_chars == OVERLAP_CHARS
        ):
            return CHUNKER_VERSION
        return f"{self.strategy}-char-{self.max_chars}-{self.overlap_chars}"

    def as_dict(self) -> dict[str, object]:
        return {
            "strategy": self.strategy,
            "max_chars": self.max_chars,
            "overlap_chars": self.overlap_chars,
            "version": self.version,
        }


def default_chunker_config(strategy: str = "structure") -> ChunkerConfig:
    """Strategy defaults: structure 3000/200 (M1), fixed 1200/200 (M3)."""
    if strategy == "fixed":
        return ChunkerConfig(
            strategy="fixed",
            max_chars=FIXED_MAX_CHUNK_CHARS,
            overlap_chars=FIXED_OVERLAP_CHARS,
        )
    return ChunkerConfig(strategy="structure")


def _sections(text: str) -> list[tuple[str, str]]:
    normalized = normalize_text(text)
    if not normalized:
        return []
    heading_stack: list[tuple[int, str]] = []
    sections: list[tuple[str, str]] = []
    current_lines: list[str] = []
    current_heading = ""
    in_fence = False

    def flush() -> None:
        body = "\n".join(current_lines).strip()
        if body:
            sections.append((current_heading, body))
        current_lines.clear()

    for line in normalized.split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        match = None if in_fence else _HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            title = match.group(2).strip()
            heading_stack = [
                (stack_level, stack_title)
                for stack_level, stack_title in heading_stack
                if stack_level < level
            ]
            heading_stack.append((level, title))
            current_heading = " > ".join(stack_title for _stack_level, stack_title in heading_stack)
        else:
            current_lines.append(line)
    flush()
    return sections


def _split_paragraph(paragraph: str, limit: int) -> list[str]:
    if len(paragraph) <= limit:
        return [paragraph]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_SPLIT_RE.split(paragraph):
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) > limit:
            if current:
                pieces.append(current)
                current = ""
            start = 0
            while start < len(sentence):
                pieces.append(sentence[start : start + limit].strip())
                start += limit
            continue
        candidate = sentence if not current else f"{current} {sentence}"
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    return [piece for piece in pieces if piece]


def _with_overlap(pieces: list[str], overlap_chars: int) -> list[str]:
    if overlap_chars <= 0 or len(pieces) <= 1:
        return pieces
    result: list[str] = []
    for index, piece in enumerate(pieces):
        if index == 0:
            result.append(piece)
            continue
        tail = result[-1][-overlap_chars:]
        boundary = tail.find(" ")
        if boundary != -1 and boundary < len(tail) - 1:
            tail = tail[boundary + 1 :]
        combined = f"{tail} {piece}".strip()
        result.append(combined)
    return result


def _fixed_chunks(text: str, *, max_chars: int, overlap_chars: int) -> list[ChunkDraft]:
    """Split text into fixed-size character windows with overlap, ignoring headings.

    Each window is at most ``max_chars`` characters. Whitespace at the end of
    the window is left for the next chunk by snapping to the last whitespace in
    the final 20% of a non-final window when one exists. The next window starts
    ``overlap_chars`` before the current window's end (skipping whitespace), so
    a full window is not repeated verbatim.
    """
    normalized = normalize_text(text)
    if not normalized:
        return []
    drafts: list[ChunkDraft] = []
    length = len(normalized)
    start = 0
    ordinal = 0
    while start < length:
        hard_end = min(start + max_chars, length)
        end = hard_end
        if hard_end < length:
            boundary = -1
            search_from = start + max(1, int(max_chars * 0.8))
            for separator in (" ", "\n", "\t"):
                position = normalized.rfind(separator, search_from, hard_end)
                if position > boundary:
                    boundary = position
            if boundary > start:
                end = boundary
        piece = normalized[start:end].strip()
        if piece:
            drafts.append(ChunkDraft(ordinal=ordinal, heading=None, text=piece))
            ordinal += 1
        if end >= length:
            break
        next_start = end - overlap_chars
        if next_start <= start:
            next_start = end
        while next_start < length and normalized[next_start].isspace():
            next_start += 1
        start = next_start
    return drafts


def chunk_document(
    text: str,
    *,
    max_chars: int = MAX_CHUNK_CHARS,
    overlap_chars: int = OVERLAP_CHARS,
    strategy: str = "structure",
) -> list[ChunkDraft]:
    """Split a markdown/plain document into ordered chunks.

    Default ``strategy="structure"`` preserves the M1 chunker exactly. Pass
    ``strategy="fixed"`` for fixed-size windows with overlap and no headings.
    """
    if strategy not in VALID_STRATEGIES:
        raise ValueError(
            f"Unsupported chunking strategy: {strategy!r}; expected one of {VALID_STRATEGIES}."
        )
    if max_chars < 500:
        raise ValueError("max_chars must be at least 500")
    if strategy == "fixed":
        if overlap_chars < 0 or overlap_chars >= max_chars:
            raise ValueError("overlap_chars must be between 0 and max_chars - 1")
        return _fixed_chunks(text, max_chars=max_chars, overlap_chars=overlap_chars)
    drafts: list[ChunkDraft] = []
    ordinal = 0

    for heading, body in _sections(text):
        prefix = f"{heading}\n\n" if heading else ""
        budget = max(200, max_chars - len(prefix))
        paragraphs = [part.strip() for part in _PARAGRAPH_SPLIT_RE.split(body) if part.strip()]
        current: list[str] = []
        current_len = 0

        def flush(heading: str = heading, prefix: str = prefix) -> None:
            nonlocal current, current_len, ordinal
            if current:
                body_text = "\n\n".join(current)
                drafts.append(
                    ChunkDraft(ordinal=ordinal, heading=heading or None, text=prefix + body_text)
                )
                ordinal += 1
                current = []
                current_len = 0

        for paragraph in paragraphs:
            if len(paragraph) > budget:
                flush()
                pieces = _with_overlap(_split_paragraph(paragraph, budget), overlap_chars)
                for piece in pieces:
                    drafts.append(
                        ChunkDraft(
                            ordinal=ordinal, heading=heading or None, text=(prefix + piece).strip()
                        )
                    )
                    ordinal += 1
                continue
            separator = 2 if current else 0
            if current and current_len + separator + len(paragraph) > budget:
                flush()
                separator = 0
            current.append(paragraph)
            current_len += separator + len(paragraph)
        flush()

    return drafts


def chunk_with_config(text: str, config: ChunkerConfig) -> list[ChunkDraft]:
    """Chunk ``text`` with a validated :class:`ChunkerConfig`."""
    validated = config.validate()
    return chunk_document(
        text,
        max_chars=validated.max_chars,
        overlap_chars=validated.overlap_chars,
        strategy=validated.strategy,
    )
