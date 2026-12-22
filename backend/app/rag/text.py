"""Text normalization and conservative HTML-to-markdown extraction."""

from __future__ import annotations

import re
from html.parser import HTMLParser

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TRAILING_SPACE_RE = re.compile(r"[ \t]+$")
_MANY_BLANK_RE = re.compile(r"\n{3,}")

_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "head", "template"})
_HEADING_LEVELS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 4, "h6": 4}
_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "main",
        "aside",
        "ul",
        "ol",
        "table",
        "tr",
        "blockquote",
        "pre",
        "hr",
        "dl",
        "dt",
        "dd",
        "figure",
        "figcaption",
    }
)


def normalize_text(text: str) -> str:
    """Normalize line endings, strip control characters, and trim blank runs."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _CONTROL_RE.sub("", cleaned)
    lines = [_TRAILING_SPACE_RE.sub("", line) for line in cleaned.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = _MANY_BLANK_RE.sub("\n\n", cleaned)
    return cleaned.strip()


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._title_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag == "title":
            self._in_title = True
            self._title_parts.append("")
            return
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "br":
            self._parts.append("\n")
            return
        if tag in _HEADING_LEVELS:
            level = _HEADING_LEVELS[tag]
            self._parts.append("\n\n" + "#" * level + " ")
            return
        if tag == "li":
            self._parts.append("\n- ")
            return
        if tag in _BLOCK_TAGS:
            self._parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return
        if tag in _SKIP_TAGS:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag in _HEADING_LEVELS:
            self._parts.append("\n\n")
            return
        if tag == "li":
            self._parts.append("\n")
            return
        if tag in _BLOCK_TAGS:
            self._parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._skip_depth:
            return
        self._parts.append(data)

    def title(self) -> str | None:
        value = normalize_text("".join(self._title_parts)).replace("\n", " ")
        return value or None

    def body(self) -> str:
        joined = "".join(self._parts)
        # Trim spaces around explicit newlines without collapsing wrapped prose.
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in joined.split("\n")]
        return normalize_text("\n".join(lines))


def extract_html(html_text: str) -> tuple[str, str | None]:
    """Return (markdown-ish text, html title) from a fetched HTML document."""
    parser = _TextExtractor()
    parser.feed(html_text)
    parser.close()
    return parser.body(), parser.title()


def first_heading(text: str) -> str | None:
    """Return the first markdown heading (levels 1-4), if any."""
    for line in text.splitlines():
        match = re.match(r"^\s{0,3}#{1,4}\s+(.+?)\s*#*\s*$", line)
        if match:
            return match.group(1).strip()
    return None
