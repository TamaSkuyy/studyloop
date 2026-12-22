from app.rag.text import extract_html, first_heading, normalize_text


def test_normalize_text_handles_line_endings_and_control_chars() -> None:
    raw = "  Hello\r\nWorld  \r\n\r\n\r\nNext\x00line\x07\t\r\n"
    assert normalize_text(raw) == "Hello\nWorld\n\nNextline"


def test_extract_html_drops_scripts_and_keeps_structure() -> None:
    html = (
        "<html><head><title>Study Notes</title><style>body{color:red}</style></head>"
        "<body><h1>Main Heading</h1><script>alert('x')</script>"
        "<p>First paragraph.</p><ul><li>Alpha</li><li>Beta</li></ul></body></html>"
    )
    body, title = extract_html(html)
    assert title == "Study Notes"
    assert "# Main Heading" in body
    assert "First paragraph." in body
    assert "- Alpha" in body
    assert "- Beta" in body
    assert "alert(" not in body
    assert "color:red" not in body


def test_extract_html_unescapes_entities() -> None:
    body, title = extract_html("<p>a &amp; b &lt; c</p>")
    assert title is None
    assert "a & b < c" in body


def test_first_heading_variants() -> None:
    assert first_heading("\n\n## Part A ##\nbody") == "Part A"
    assert first_heading("#### Deep") == "Deep"
    assert first_heading("##### too deep") is None
    assert first_heading("no heading") is None
