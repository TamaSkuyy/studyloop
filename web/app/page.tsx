import { redirect } from "next/navigation";

import { ApiErrorPanel } from "@/components/api-error-panel";
import { CreateNotebookForm } from "@/components/create-notebook-form";
import { Masthead } from "@/components/masthead";
import { NotebookList } from "@/components/notebook-list";
import { SiteFooter } from "@/components/site-footer";
import { Stamp } from "@/components/stamp";
import { ApiError, getMeta, listNotebooks } from "@/lib/api";
import { requireSession } from "@/lib/auth";
import { notebookLabel, providerHeaderNote, providerStampLabel } from "@/lib/format";
import type { Meta, NotebookSummary } from "@/lib/types";

export const dynamic = "force-dynamic";

function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) {
    return error;
  }
  // Log only the message: never leak request details or credentials.
  console.error(
    "HomePage failed to load the library:",
    error instanceof Error ? error.message : "unknown error",
  );
  return new ApiError("StudyLoop could not load the notebook library. Try again.", 500);
}

export default async function HomePage() {
  // M3: redirect to /login?next=/ only when auth is enabled and signed out.
  const authState = await requireSession("/");
  const [metaResult, notebooksResult] = await Promise.allSettled([getMeta(), listNotebooks()]);

  const meta: Meta | null = metaResult.status === "fulfilled" ? metaResult.value : null;
  const notebooks: NotebookSummary[] | null =
    notebooksResult.status === "fulfilled" ? notebooksResult.value : null;
  const listError =
    notebooksResult.status === "rejected" ? asApiError(notebooksResult.reason) : null;

  // A session that expired between the guard and this read: sign in again.
  if (listError?.status === 401) {
    redirect(`/login?next=${encodeURIComponent("/")}`);
  }

  return (
    <div className="page">
      <Masthead auth={authState} current="library" />

      <main id="main">
        <section className="hero hero-compact home-hero" aria-labelledby="hero-heading">
          <div className="hero-main">
            <p className="eyebrow">The Grounded Study Loop</p>
            <h1 id="hero-heading">
              Study, with the{" "}
              <span className="hero-em">
                <em>evidence in view.</em>
              </span>
            </h1>
          </div>
          <div className="hero-aside">
            <p className="lede">
              Collect the notes and pages you are studying, then ask questions that cite the exact
              chunks they used — or a refusal when the evidence is not there. Turn the same
              sources into quizzes and flashcards, review with spaced repetition, and track
              mastery from your own answers. The study assistant plans reviews and drafts study
              material, but never invents ratings or attempts.
            </p>
            {meta ? (
              <p className="provider-line">
                <Stamp tone="neutral">{providerStampLabel(meta.provider)}</Stamp>
                <span>{providerHeaderNote(meta.provider)}</span>
              </p>
            ) : null}
          </div>
        </section>

        <section className="library-grid" aria-label="Notebook library">
          <div className="panel create-panel">
            <div className="panel-head">
              <h2>New Notebook</h2>
            </div>
            <p className="panel-intro">
              Start with a course, paper, or topic. You will add sources in the workspace next.
            </p>
            <CreateNotebookForm />
          </div>

          {listError ? (
            <ApiErrorPanel error={listError} retryHref="/" />
          ) : (
            <div className="panel library-panel">
              <div className="panel-head">
                <h2>Your Notebooks</h2>
                {notebooks ? (
                  <Stamp tone={notebooks.length > 0 ? "neutral" : "warn"}>
                    {notebookLabel(notebooks.length)}
                  </Stamp>
                ) : null}
              </div>
              <NotebookList notebooks={notebooks ?? []} />
            </div>
          )}
        </section>
      </main>

      <SiteFooter />
    </div>
  );
}
