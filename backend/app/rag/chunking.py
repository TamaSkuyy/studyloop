"""Structure-aware markdown chunking.

Headings (levels 1-4, outside code fences) define sections. Each chunk carries
its heading path, and long sections are split on paragraph then sentence
boundaries with a small character overlap. Sizes are tracked in characters;
roughly 4 characters per token keeps chunks inside the 400-800 token range.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.rag.text import normalize_text

CHUNKER_VERSION = "markdown-char-v1"
MAX_CHUNK_CHARS = 3000
OVERLAP_CHARS = 200

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    ordinal: int
    heading: str | None
    text: str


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


def chunk_document(
    text: str,
    *,
    max_chars: int = MAX_CHUNK_CHARS,
    overlap_chars: int = OVERLAP_CHARS,
) -> list[ChunkDraft]:
    """Split a markdown/plain document into ordered chunks."""
    if max_chars < 500:
        raise ValueError("max_chars must be at least 500")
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
