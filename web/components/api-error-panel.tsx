import Link from "next/link";

import type { ApiError } from "@/lib/api";
import { Stamp } from "@/components/stamp";

/**
 * Friendly failure panel for API problems: "API unreachable" with a retry link
 * when no response arrived, or the API's normalized error message otherwise.
 */
export function ApiErrorPanel({
  error,
  retryHref,
  backHref,
  backLabel = "Back to library",
  retryLabel = "Retry",
}: {
  error: ApiError;
  retryHref: string;
  backHref?: string;
  backLabel?: string;
  retryLabel?: string;
}) {
  const unreachable = error.status === 0;
  const serverError = error.status >= 500;
  const stamp = unreachable
    ? "API unreachable"
    : serverError
      ? `API error · ${error.status}`
      : `Request failed · ${error.status}`;
  const heading = unreachable ? "API unreachable" : "StudyLoop could not load this page";

  return (
    <div className="panel error-panel" role="alert">
      <div className="panel-head">
        <h2>{heading}</h2>
        <Stamp tone="error">{stamp}</Stamp>
      </div>
      <p className="error-panel-message">{error.message}</p>
      <p className="panel-note">
        The web app is running; the StudyLoop API did not answer as expected. Check that the API
        service is up and that <code>API_URL</code> points at it, then retry. Nothing is cached,
        so a retry reads the live state.
      </p>
      <div className="error-panel-actions">
        {/* Plain anchor: a full load always re-runs the server component. */}
        <a className="button button-primary" href={retryHref}>
          {retryLabel}
        </a>
        {backHref ? (
          <Link className="button button-quiet" href={backHref}>
            {backLabel}
          </Link>
        ) : null}
      </div>
    </div>
  );
}
