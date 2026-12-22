import Link from "next/link";

import { ArrowRightIcon } from "@/components/icons";
import { Stamp } from "@/components/stamp";
import { formatDate, sourceLabel, sourceReadiness } from "@/lib/format";
import type { NotebookSummary } from "@/lib/types";

/** Server-rendered notebook library list. */
export function NotebookList({ notebooks }: { notebooks: NotebookSummary[] }) {
  if (notebooks.length === 0) {
    return (
      <div className="empty-state">
        <p className="empty-title">No notebooks yet</p>
        <p className="empty-body">
          Create your first notebook with the form on this page, then add Markdown notes, plain
          text, or a URL. Your library will list them here with source readiness and recent
          activity.
        </p>
      </div>
    );
  }

  return (
    <ul className="notebook-list">
      {notebooks.map((notebook) => {
        const readiness = sourceReadiness(
          notebook.ready_source_count,
          notebook.source_count,
        );
        const href = `/notebooks/${encodeURIComponent(notebook.id)}`;
        return (
          <li key={notebook.id} className="notebook-row">
            <div className="notebook-main">
              <h3 className="notebook-title">
                <Link href={href}>{notebook.title}</Link>
              </h3>
              <p className="notebook-meta">
                <span>{sourceLabel(notebook.source_count)}</span>
                <span className="meta-sep" aria-hidden="true">
                  ·
                </span>
                <span>Updated {formatDate(notebook.updated_at)}</span>
              </p>
            </div>
            <div className="notebook-side">
              <Stamp tone={readiness.tone}>{readiness.label}</Stamp>
              <Link
                className="button button-quiet notebook-open"
                href={href}
                aria-label={`Open notebook: ${notebook.title}`}
              >
                Open notebook
                <ArrowRightIcon />
              </Link>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
