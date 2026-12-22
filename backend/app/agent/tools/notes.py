"""The write_note tool: registry-backed evidence, redacted content."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.agent.contracts import ToolContext, ToolError, ToolOutcome, ToolSpec
from app.agent.trace import redact
from app.services import study

MAX_NOTE_TEXT_CHARS = 4000


class WriteNoteArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        min_length=1,
        max_length=MAX_NOTE_TEXT_CHARS,
        description="Note content. Cite evidence chunk ids inline as [chunk_id].",
    )
    evidence_chunk_ids: list[UUID] = Field(
        default_factory=list,
        description="Evidence chunk ids surfaced earlier in this run that support the note.",
    )


async def _write_note(ctx: ToolContext, args: WriteNoteArgs) -> ToolOutcome:
    if not args.text.strip():
        raise ToolError("invalid_arguments", "text must not be blank.")
    chunk_ids: list[str] = []
    for raw_id in args.evidence_chunk_ids:
        ref = ctx.registry.get(str(raw_id))
        if ref is None:
            raise ToolError(
                "permission_denied",
                "A note may only cite evidence chunk ids that were surfaced in this run.",
            )
        if ref.chunk_id not in chunk_ids:
            chunk_ids.append(ref.chunk_id)
    content = redact(args.text.strip(), ctx.settings)
    if not isinstance(content, str) or not content.strip():
        content = str(args.text.strip())
    note = await study.create_note(
        ctx.conn,
        ctx.notebook_id,
        content=content,
        evidence_chunk_ids=chunk_ids,
        created_by="agent",
        run_id=ctx.run_id,
        settings=ctx.settings,
    )
    note_id = note.get("id") if isinstance(note, dict) else None
    if note_id is None:
        raise ToolError("internal_error", "The note could not be saved.")
    return ToolOutcome(
        result={"note_id": str(note_id), "citations": chunk_ids},
        side_effect={"note_id": str(note_id)},
    )


SPECS: list[ToolSpec] = [
    ToolSpec(
        name="write_note",
        description=(
            "Save a short study note in this notebook. evidence_chunk_ids may only include "
            "chunk ids already surfaced in this run; cite them inline in the text as "
            "[chunk_id]. Returns the note id and resolved citation chunk ids."
        ),
        arguments_model=WriteNoteArgs,
        handler=_write_note,
    ),
]
