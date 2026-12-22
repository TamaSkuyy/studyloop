import type { ReactNode } from "react";

import { Stamp } from "@/components/stamp";
import type { ChatMessage, Citation } from "@/lib/types";

/**
 * Inline citation markers:
 * - `[E1]` — M1 grounded-chat marker, resolved against `citation.evidence_id`.
 * - `[<uuid>]` — M2 study-assistant marker, resolved against `citation.chunk_id`
 *   and displayed as the resolved citation's `evidence_id` (for example `C1`).
 * Anything else, or a marker with no matching citation, stays literal text.
 */
const CITE_PATTERN =
  /(\[E\d+\]|\[[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\])/g;
const CITE_TOKEN = /^\[(E\d+)\]$/;
const CHUNK_TOKEN = /^\[([0-9a-fA-F-]{36})\]$/;

/**
 * Render an assistant answer as plain text (never HTML) with inline signals
 * turned into citation chips when they resolve to a validated citation:
 * M1 `[E#]` markers and study-assistant `[chunk_id]` markers. Refusal answers
 * never show citation chips or a citation list.
 */
export function AnswerContent({
  turnIndex,
  message,
}: {
  turnIndex: number;
  message: ChatMessage;
}) {
  const refused = message.insufficient_evidence === true;
  const citations = refused ? [] : message.citations;
  const citationById = new Map<string, Citation>();
  const citationByChunkId = new Map<string, Citation>();
  for (const citation of citations) {
    citationById.set(citation.evidence_id, citation);
    if (citation.chunk_id) {
      citationByChunkId.set(citation.chunk_id.toLowerCase(), citation);
    }
  }

  const parts: ReactNode[] = message.content.split(CITE_PATTERN).map((part, index) => {
    const evidenceToken = CITE_TOKEN.exec(part);
    if (evidenceToken) {
      const evidenceId = evidenceToken[1];
      const citation = citationById.get(evidenceId);
      if (!citation) {
        return part;
      }
      return (
        <a
          key={`cite-${index}`}
          className="cite-chip"
          href={`#evidence-${turnIndex}-${evidenceId}`}
          aria-label={`Citation ${evidenceId}: ${citation.source_title}${
            citation.heading ? `, ${citation.heading}` : ""
          }`}
        >
          {evidenceId}
        </a>
      );
    }

    const chunkToken = CHUNK_TOKEN.exec(part);
    if (chunkToken) {
      const citation = citationByChunkId.get(chunkToken[1].toLowerCase());
      if (!citation) {
        return part;
      }
      const label = citation.evidence_id;
      return (
        <a
          key={`cite-${index}`}
          className="cite-chip"
          href={`#evidence-${turnIndex}-${label}`}
          aria-label={`Citation ${label}: ${citation.source_title}${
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
    <div className="answer">
      {refused ? (
        <p className="refusal-note">
          <Stamp tone="warn">Insufficient evidence</Stamp>
          <span className="refusal-text">
            The sources do not contain enough evidence to answer this question, so StudyLoop
            refused instead of guessing.
          </span>
        </p>
      ) : null}

      <div className="answer-text">{parts}</div>

      {citations.length > 0 ? (
        <section className="citations" aria-label="Citations">
          <p className="citations-label">Citations</p>
          <ol className="citation-list">
            {citations.map((citation) => {
              const anchorId = `evidence-${turnIndex}-${citation.evidence_id}`;
              return (
                <li key={citation.evidence_id} id={anchorId} className="citation">
                  <p className="citation-head">
                    <span className="citation-id">{citation.evidence_id}</span>
                    <span aria-hidden="true"> — </span>
                    <span className="citation-source">{citation.source_title}</span>
                    {citation.heading ? (
                      <>
                        <span aria-hidden="true"> · </span>
                        <span className="citation-heading">{citation.heading}</span>
                      </>
                    ) : null}
                    <span className="citation-ordinal"> (chunk {citation.ordinal})</span>
                  </p>
                  <p className="citation-snippet">{citation.snippet}</p>
                </li>
              );
            })}
          </ol>
        </section>
      ) : null}
    </div>
  );
}
