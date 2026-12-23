"use client";

import Link from "next/link";
import { useEffect } from "react";

import { Masthead } from "@/components/masthead";

/**
 * Route-level error boundary for pages under the root layout. Catches render
 * and server-component failures that are not API 4xx (those render inline
 * `ApiErrorPanel`s with specific copy). Never prints a stack trace or raw
 * exception text into the page; the digest is a safe reference for logs.
 */
export default function RootError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    // Message only — no objects, headers, or request data.
    console.error("Route error boundary:", error.message);
  }, [error]);

  return (
    <div className="page">
      <Masthead />
      <main id="main">
        <section className="workspace-head">
          <p className="eyebrow">Something went wrong</p>
          <div className="workspace-title-row">
            <h1>This page could not be rendered</h1>
          </div>
        </section>

        <section className="panel error-panel" role="alert">
          <h2>Unexpected error</h2>
          <p className="error-panel-message">
            StudyLoop hit an unexpected error while rendering this page. Your study data was not
            changed. Try again, or return to the library.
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
