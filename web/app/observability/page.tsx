import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";

import { ApiErrorPanel } from "@/components/api-error-panel";
import { Masthead } from "@/components/masthead";
import { ObservabilityView } from "@/components/observability-view";
import { SiteFooter } from "@/components/site-footer";
import { Stamp } from "@/components/stamp";
import { ApiError } from "@/lib/api";
import { requireSession } from "@/lib/auth";
import { getObservabilitySummary } from "@/lib/study-api";
import type { ObservabilitySummary } from "@/lib/types";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "Observability — StudyLoop",
  description:
    "Usage, limits, latency, assistant runs, and recent errors for this StudyLoop stack. No secrets.",
};

const ALLOWED_HOURS = [24, 72, 168] as const;

type PageProps = {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

function firstParam(value: string | string[] | undefined): string | null {
  if (Array.isArray(value)) {
    return value[0] ?? null;
  }
  return value ?? null;
}

function parseHours(raw: string | null): number {
  if (!raw) {
    return 24;
  }
  const parsed = Number.parseInt(raw, 10);
  return (ALLOWED_HOURS as readonly number[]).includes(parsed) ? parsed : 24;
}

function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) {
    return error;
  }
  console.error(
    "ObservabilityPage failed to load data:",
    error instanceof Error ? error.message : "unknown error",
  );
  return new ApiError("StudyLoop could not load observability. Try again.", 500);
}

function hoursHref(hours: number): string {
  return hours === 24 ? "/observability" : `/observability?hours=${hours}`;
}

/**
 * M3 observability dashboard (spec §5 / §8). Guarded like the rest of the app:
 * when auth is enabled and the visitor is signed out, redirect to
 * `/login?next=/observability...`; a 401 mid-read re-authenticates; auth
 * disabled on the stack means the page is open with no login requirement.
 */
export default async function ObservabilityPage({ searchParams }: PageProps) {
  const query = await searchParams;
  const hours = parseHours(firstParam(query.hours));
  const selfPath = hoursHref(hours);
  const authState = await requireSession(selfPath);

  let summary: ObservabilitySummary;
  try {
    summary = await getObservabilitySummary(hours);
  } catch (error) {
    const apiError = asApiError(error);
    if (apiError.status === 401) {
      redirect(`/login?next=${encodeURIComponent(selfPath)}`);
    }

    if (apiError.status === 404) {
      // Observability disabled by the operator, or an API without the route.
      return (
        <div className="page">
          <Masthead auth={authState} current="observability" />
          <main id="main">
            <section className="workspace-head">
              <p className="eyebrow">Trust &amp; Observability</p>
              <div className="workspace-title-row">
                <h1 className="workspace-title">Observability</h1>
                <Stamp tone="warn">Not enabled</Stamp>
              </div>
              <p className="workspace-meta">
                <span>This stack is not reporting usage yet.</span>
              </p>
            </section>

            <section className="panel error-panel" role="alert">
              <div className="panel-head">
                <h2>Observability is turned off or unavailable</h2>
                <Stamp tone="warn">HTTP 404</Stamp>
              </div>
              <p className="error-panel-message">
                The API answered, but it is not serving the observability summary. Either{" "}
                <code>OBSERVABILITY_ENABLED</code> is set to <code>false</code> for this stack, or
                the running API does not expose the observability endpoints yet.
              </p>
              <p className="panel-note">
                Ask the operator to enable observability and restart the API. No usage data is
                cached by the web app, so a retry reads the live state.
              </p>
              <div className="error-panel-actions">
                <a className="button button-primary" href={selfPath}>
                  Retry
                </a>
                <Link className="button button-quiet" href="/">
                  Back to library
                </Link>
              </div>
            </section>
          </main>
          <SiteFooter />
        </div>
      );
    }

    return (
      <div className="page">
        <Masthead auth={authState} current="observability" />
        <main id="main">
          <section className="workspace-head">
            <p className="eyebrow">Trust &amp; Observability</p>
            <div className="workspace-title-row">
              <h1 className="workspace-title">Observability</h1>
            </div>
          </section>
          <ApiErrorPanel
            error={apiError}
            retryHref={selfPath}
            backHref="/"
            backLabel="Back to library"
            retryLabel="Retry dashboard"
          />
        </main>
        <SiteFooter />
      </div>
    );
  }

  return (
    <div className="page">
      <Masthead auth={authState} current="observability" />
      <main id="main">
        <ObservabilityView summary={summary} hours={hours} authState={authState} />
      </main>
      <SiteFooter />
    </div>
  );
}
