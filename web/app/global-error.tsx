"use client";

import { useEffect } from "react";

import "./globals.css";

/**
 * Last-resort boundary: catches failures in the root layout itself, where the
 * normal `error.tsx` and masthead are unavailable. Must render its own
 * `<html>`/`<body>`; plain anchors avoid depending on the app router context.
 */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error("Global error boundary:", error.message);
  }, [error]);

  return (
    <html lang="en">
      <body>
        <main id="main" className="global-error-shell">
          <section className="panel error-panel" role="alert">
            <p className="eyebrow">StudyLoop</p>
            <h1>Something went wrong</h1>
            <p className="error-panel-message">
              The application shell could not be rendered. Your study data was not changed. Reload
              the page, or return to the library.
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
              <a className="button button-quiet" href="/">
                Back to library
              </a>
            </div>
          </section>
        </main>
      </body>
    </html>
  );
}
