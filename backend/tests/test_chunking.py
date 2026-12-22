import pytest

from app.rag.chunking import chunk_document


def test_headings_build_paths_and_chunk_text() -> None:
    doc = (
        "# Alpha\n\nIntro text for alpha.\n\n"
        "## Beta\n\nBeta body sentence.\n\n"
        "# Gamma\n\nGamma body.\n"
    )
    chunks = chunk_document(doc)
    assert [chunk.ordinal for chunk in chunks] == [0, 1, 2]
    assert chunks[0].heading == "Alpha"
    assert chunks[0].text == "Alpha\n\nIntro text for alpha."
    assert chunks[1].heading == "Alpha > Beta"
    assert chunks[1].text == "Alpha > Beta\n\nBeta body sentence."
    assert chunks[2].heading == "Gamma"
    assert chunks[2].text == "Gamma\n\nGamma body."


def test_headings_inside_code_fences_are_ignored() -> None:
    doc = "```\n# not a heading\n```\nAfter the fence."
    chunks = chunk_document(doc)
    assert len(chunks) == 1
    assert chunks[0].heading is None
    assert "# not a heading" in chunks[0].text
    assert "After the fence." in chunks[0].text


def test_long_section_splits_within_limit() -> None:
    sentences = [
        f"Point {index:02d} explains a distinct grounded idea about the topic."
        for index in range(40)
    ]
    doc = "# Topic\n\n" + " ".join(sentences)
    chunks = chunk_document(doc, max_chars=500, overlap_chars=0)
    assert len(chunks) > 1
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
    assert all(chunk.heading == "Topic" for chunk in chunks)
    assert all(chunk.text.startswith("Topic\n\n") for chunk in chunks)
    assert all(len(chunk.text) <= 500 for chunk in chunks)
    assert "Point 00" in chunks[0].text
    assert "Point 39" in chunks[-1].text


def test_overlap_repeats_tail_in_next_chunk() -> None:
    sentences = [
        f"Marker {index:02d} carries a unique grounded claim for the reader." for index in range(25)
    ]
    doc = "# Overlap\n\n" + " ".join(sentences)
    chunks = chunk_document(doc, max_chars=500, overlap_chars=80)
    assert len(chunks) > 1
    first_body = chunks[0].text.split("\n\n", 1)[1]
    assert first_body[-20:] in chunks[1].text


def test_empty_text_and_small_limit() -> None:
    assert chunk_document("   \n\n ") == []
    with pytest.raises(ValueError):
        chunk_document("hello", max_chars=499)
