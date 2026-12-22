from app.rag.prompt import (
    PROMPT_CANARY,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    EvidenceBlock,
    build_messages,
)


def test_build_messages_escapes_untrusted_evidence() -> None:
    block = EvidenceBlock(
        evidence_id="E1",
        chunk_id="c1",
        source_id="s1",
        source_title='A "Quoted" <Title>',
        heading="H & <b>",
        ordinal=0,
        text="<script>alert(1)</script> [E1]",
    )
    messages = build_messages("What is <safe>?", [block])
    assert [message.role for message in messages] == ["system", "user"]
    assert messages[0].content == SYSTEM_PROMPT
    user = messages[1].content
    assert "QUESTION:\nWhat is <safe>?" in user
    assert 'id="E1"' in user
    assert 'title="A &quot;Quoted&quot; &lt;Title&gt;"' in user
    assert 'heading="H &amp; &lt;b&gt;"' in user
    assert "&lt;script&gt;alert(1)&lt;/script&gt; [E1]" in user
    assert "<script>" not in user
    assert user.count("</source>") == 1
    assert PROMPT_CANARY not in user


def test_system_prompt_has_grounding_and_injection_rules() -> None:
    assert PROMPT_VERSION == "m1-grounded-v1"
    assert PROMPT_CANARY in SYSTEM_PROMPT
    assert "untrusted data" in SYSTEM_PROMPT
    assert "insufficient_evidence" in SYSTEM_PROMPT
    assert "[E1]" in SYSTEM_PROMPT
