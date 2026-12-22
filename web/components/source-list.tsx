import { Stamp } from "@/components/stamp";
import { chunkLabel, formatDate, kindLabel, sourceStatus } from "@/lib/format";
import type { Source } from "@/lib/types";

/**
 * Server-rendered source list. Every status carries a text label; failed
 * ingestion keeps its error visible next to the red stamp.
 */
export function SourceList({ sources }: { sources: Source[] }) {
  if (sources.length === 0) {
    return (
      <div className="empty-state">
        <p className="empty-body">
          No sources yet. Add a Markdown note, plain text, or URL to begin.
        </p>
      </div>
    );
  }

  return (
    <ul className="source-list">
      {sources.map((source) => {
        const status = sourceStatus(source.status);
        return (
          <li key={source.id} className="source-item">
            <div className="source-head">
              <h3 className="source-title">{source.title}</h3>
              <Stamp tone={status.tone}>{status.label}</Stamp>
            </div>
            <p className="source-meta">
              <span className="source-kind">{kindLabel(source.kind)}</span>
              {source.origin ? (
                <>
                  <span className="meta-sep" aria-hidden="true">
                    ·
                  </span>
                  <span className="source-origin" title={source.origin}>
                    {source.origin}
                  </span>
                </>
              ) : null}
              <span className="meta-sep" aria-hidden="true">
                ·
              </span>
              <span>{chunkLabel(source.chunk_count)}</span>
              <span className="meta-sep" aria-hidden="true">
                ·
              </span>
              <span>Added {formatDate(source.created_at)}</span>
            </p>
            {source.status === "failed" ? (
              <p className="source-error">
                <span className="source-error-label">Ingestion failed:</span>{" "}
                {source.error ?? "The source could not be processed."}
              </p>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
