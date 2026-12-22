import Link from "next/link";

import { Stamp } from "@/components/stamp";

/** Friendly 404 panel with one clear way back to the notebook library. */
export function NotFoundPanel({
  title,
  message,
  homeLabel = "Back to library",
}: {
  title: string;
  message: string;
  homeLabel?: string;
}) {
  return (
    <div className="panel not-found-panel">
      <div className="panel-head">
        <h2>{title}</h2>
        <Stamp tone="warn">Not found · 404</Stamp>
      </div>
      <p className="not-found-message">{message}</p>
      <div className="error-panel-actions">
        <Link className="button button-primary" href="/">
          {homeLabel}
        </Link>
      </div>
    </div>
  );
}
