"use client";

import Link from "next/link";
import { useEffect } from "react";

import { Masthead } from "@/components/masthead";

/**
 * Error boundary for `/notebooks/[id]`. Missing notebooks are handled by
 * `not-found.tsx`; this catches unexpected render failures in a study tab.
 * Offers a retry and a safe way back; never shows raw exception text.
 */
export default function NotebookError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error("Notebook error boundary:", error.message);
  }, [error]);

  return (
    <div className="page">
      <Masthead />
      <main id="main">
        <section className="workspace-head">
          <p className="eyebrow">Something went wrong</p>
          <div className="workspace-title-row">
            <h1>Notebook unavailable</h1>
          </div>
        </section>

        <section className="panel error-panel" role="alert">
          <h2>Unexpected error</h2>
          <p className="error-panel-message">
            StudyLoop hit an unexpected error while rendering this notebook. Your study data was
            not changed. Try again, or return to the library.
          </p>
          {error.digest ? (
            <p className="panel-note">
              Reference for the operator: <code>{error.digest}</code>
            </p>
          ) : null}
          <div className="error-panel-actions">
            <button className="button button-primary" type="button" onClick={reset}>
              Try again
            </button>
            <Link className="button button-quiet" href="/">
              Back to library
            </Link>
          </div>
        </section>
      </main>
    </div>
  );
}
