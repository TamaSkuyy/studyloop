import Link from "next/link";
import type { ReactNode } from "react";

import { Stamp } from "@/components/stamp";
import { formatDateTime } from "@/lib/format";
import type { Note } from "@/lib/types";

/** Inline `[chunk_id]` markers in stored note Markdown, resolved to `S#` chips. */
const NOTE_MARKER_PATTERN = /\[([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]/g;

/**
 * Notes written by the study assistant (or the learner), each with the source
 * context it was grounded in. Notes are records, not chat: they persist here.
 */
export function NotesList({ notebookId, notes }: { notebookId: string; notes: Note[] }) {
  const assistantHref = `/notebooks/${encodeURIComponent(notebookId)}?tab=assistant`;

  if (notes.length === 0) {
    return (
      <div className="empty-state">
        <p className="empty-title">No notes yet</p>
        <p className="empty-body">
          Ask the study assistant to write a note — for example, “Write a note on the key ideas” —
          and it appears here with the sources it was grounded in.
        </p>
        <p>
          <Link className="button button-quiet" href={assistantHref}>
            Open study assistant
          </Link>
        </p>
      </div>
    );
  }

  return (
    <ul className="note-list">
      {notes.map((note) => {
        const citationByChunkId = new Map<string, number>();
        note.citations.forEach((citation, citationIndex) => {
          citationByChunkId.set(citation.chunk_id.toLowerCase(), citationIndex);
        });
        const contentParts: ReactNode[] = note.content
          .split(NOTE_MARKER_PATTERN)
          .map((part, partIndex) => {
            const citationIndex = citationByChunkId.get(part.toLowerCase());
            if (partIndex % 2 === 1 && citationIndex !== undefined) {
              const label = `S${citationIndex + 1}`;
              const citation = note.citations[citationIndex];
              return (
                <a
                  key={`note-cite-${partIndex}`}
                  className="cite-chip"
                  href={`#note-source-${note.id}-${citationIndex}`}
                  aria-label={`Source ${label}: ${citation.source_title}${
                    citation.heading ? `, ${citation.heading}` : ""
                  }`}
                >
                  {label}
                </a>
              );
            }
            return part;
          });

        return (
          <li key={note.id} className="note-item">
            <div className="note-head">
              <Stamp tone="neutral">
                {note.created_by === "agent" ? "Agent note" : "Your note"}
              </Stamp>
              <span className="note-meta">{formatDateTime(note.created_at)}</span>
              {note.run_id ? (
                <Link
                  className="note-run-link"
                  href={`${assistantHref}&run=${encodeURIComponent(note.run_id)}#run-trace`}
                >
                  View run
                </Link>
              ) : null}
            </div>
            <p className="note-content">{contentParts}</p>
            {note.citations.length > 0 ? (
              <div className="note-citations">
                <p className="feedback-label">Sources</p>
                <ul>
                  {note.citations.map((citation, citationIndex) => (
                    <li
                      key={`${citation.chunk_id || citation.source_id}:${citationIndex}`}
                      id={`note-source-${note.id}-${citationIndex}`}
                    >
                      <span className="note-citation-source">
                        S{citationIndex + 1} — {citation.source_title}
                        {citation.heading ? ` · ${citation.heading}` : ""}
                      </span>
                      {citation.snippet ? (
                        <span className="note-citation-snippet"> “{citation.snippet}”</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : note.evidence_chunk_ids.length > 0 ? (
              <p className="quiz-evidence-refs">
                <span className="feedback-label">Evidence chunks</span>{" "}
                {note.evidence_chunk_ids.map((chunkId) => (
                  <code key={chunkId} title={chunkId}>
                    {chunkId.slice(0, 8)}…
                  </code>
                ))}
              </p>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
