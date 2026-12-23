import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import type { ReactNode } from "react";

import { ApiErrorPanel } from "@/components/api-error-panel";
import { AssistantView } from "@/components/assistant-view";
import { ChatPanel } from "@/components/chat-panel";
import { FormError } from "@/components/form-message";
import { ArrowLeftIcon } from "@/components/icons";
import { Masthead } from "@/components/masthead";
import { ProgressView } from "@/components/progress-view";
import { QuizzesView } from "@/components/quizzes-view";
import { ReviewView } from "@/components/review-view";
import { SiteFooter } from "@/components/site-footer";
import { SourceForm } from "@/components/source-form";
import { SourceList } from "@/components/source-list";
import { Stamp } from "@/components/stamp";
import { StudyTabs, asStudyTab, notebookTabHref } from "@/components/study-tabs";
import { ApiError, getMeta, getNotebook } from "@/lib/api";
import { requireSession } from "@/lib/auth";
import {
  formatDate,
  providerHeaderNote,
  providerStampLabel,
  sourceLabel,
  sourceReadiness,
} from "@/lib/format";
import {
  getAgentRun,
  getProgress,
  getQuiz,
  listAgentRuns,
  listFlashcards,
  listNotes,
  listQuizzes,
} from "@/lib/study-api";
import type {
  AgentRunDetail,
  AgentRunSummary,
  FlashcardList,
  Meta,
  Note,
  ProgressResponse,
  QuizDetail,
  QuizSummary,
} from "@/lib/types";

export const dynamic = "force-dynamic";

type PageProps = {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

type Settled<T> = { data: T; error: null } | { data: null; error: ApiError };

function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) {
    return error;
  }
  console.error(
    "NotebookPage failed to load data:",
    error instanceof Error ? error.message : "unknown error",
  );
  return new ApiError("StudyLoop could not load this notebook. Try again.", 500);
}

/** Run one API read without letting its failure blank the rest of the page. */
async function settle<T>(promise: Promise<T>): Promise<Settled<T>> {
  try {
    return { data: await promise, error: null };
  } catch (error) {
    return { data: null, error: asApiError(error) };
  }
}

function firstParam(value: string | string[] | undefined): string | null {
  if (Array.isArray(value)) {
    return value[0] ?? null;
  }
  return value ?? null;
}

function TabError({
  heading,
  error,
  retryHref,
  children,
}: {
  heading: string;
  error: ApiError;
  retryHref: string;
  children?: ReactNode;
}) {
  return (
    <section className="panel" aria-labelledby="tab-error-heading">
      <h2 id="tab-error-heading">{heading}</h2>
      <FormError message={error.message} />
      {children ? <p className="panel-note">{children}</p> : null}
      <p>
        <Link className="button button-quiet" href={retryHref}>
          Retry
        </Link>
      </p>
    </section>
  );
}

export default async function NotebookPage({ params, searchParams }: PageProps) {
  const { id } = await params;
  const query = await searchParams;
  const tab = asStudyTab(firstParam(query.tab));
  const quizId = firstParam(query.quiz);
  const runId = firstParam(query.run);

  // M3: guard before reading data so signed-out visitors cannot probe notebooks.
  const selfParams = new URLSearchParams();
  if (tab !== "library") {
    selfParams.set("tab", tab);
  }
  if (quizId) {
    selfParams.set("quiz", quizId);
  }
  if (runId) {
    selfParams.set("run", runId);
  }
  const selfQuery = selfParams.toString();
  const selfPath = `/notebooks/${encodeURIComponent(id)}${selfQuery ? `?${selfQuery}` : ""}`;
  const authState = await requireSession(selfPath);

  // Fetch notebook detail and capability meta in parallel.
  const [notebookResult, metaResult] = await Promise.allSettled([
    getNotebook(id),
    getMeta(),
  ]);

  const meta: Meta | null = metaResult.status === "fulfilled" ? metaResult.value : null;

  if (notebookResult.status === "rejected") {
    const error = asApiError(notebookResult.reason);
    // Session expired between the guard and the read: sign in again, then return.
    if (error.status === 401) {
      redirect(`/login?next=${encodeURIComponent(selfPath)}`);
    }
    // 422 here means the route id is not a valid notebook id: treat it as missing.
    if (error.status === 404 || error.status === 422) {
      notFound();
    }
    return (
      <div className="page">
        <Masthead auth={authState} current="library" />
        <main id="main">
          <header className="workspace-head">
            <Link className="back-link" href="/">
              <ArrowLeftIcon />
              Back to library
            </Link>
            <h1 className="workspace-title">Notebook unavailable</h1>
          </header>
          <ApiErrorPanel
            error={error}
            retryHref={`/notebooks/${encodeURIComponent(id)}`}
            backHref="/"
          />
        </main>
        <SiteFooter />
      </div>
    );
  }

  const notebook = notebookResult.value;
  const readiness = sourceReadiness(notebook.ready_source_count, notebook.source_count);
  const provider = meta?.provider ?? null;
  const retryHref = notebookTabHref(notebook.id, tab);

  // M2 tab data is fetched only for the active tab and read in parallel.
  const readySources = notebook.sources
    .filter((source) => source.status === "ready")
    .map((source) => ({ id: source.id, title: source.title }));

  let quizzes: QuizSummary[] | null = null;
  let quizzesError: ApiError | null = null;
  let selectedQuiz: QuizDetail | null = null;
  let selectedQuizError: ApiError | null = null;

  let dueList: FlashcardList | null = null;
  let allList: FlashcardList | null = null;
  let reviewError: ApiError | null = null;

  let progress: ProgressResponse | null = null;
  let progressError: ApiError | null = null;
  let notes: Note[] | null = null;
  let notesError: string | null = null;

  let runs: AgentRunSummary[] | null = null;
  let runsError: string | null = null;
  let selectedRun: AgentRunDetail | null = null;
  let selectedRunError: string | null = null;

  if (tab === "quizzes") {
    const [quizzesResult, quizResult] = await Promise.all([
      settle(listQuizzes(notebook.id)),
      quizId ? settle(getQuiz(notebook.id, quizId)) : Promise.resolve(null),
    ]);
    if (quizzesResult.error) {
      quizzesError = quizzesResult.error;
    } else {
      quizzes = quizzesResult.data;
    }
    if (quizResult) {
      if (quizResult.error) {
        selectedQuizError = quizResult.error;
      } else {
        selectedQuiz = quizResult.data;
      }
    }
  } else if (tab === "review") {
    const [dueResult, allResult] = await Promise.all([
      settle(listFlashcards(notebook.id, { due: true })),
      settle(listFlashcards(notebook.id)),
    ]);
    if (dueResult.error || allResult.error) {
      reviewError = (dueResult.error ?? allResult.error) as ApiError;
    } else {
      dueList = dueResult.data;
      allList = allResult.data;
    }
  } else if (tab === "progress") {
    const [progressResult, notesResult] = await Promise.all([
      settle(getProgress(notebook.id)),
      settle(listNotes(notebook.id)),
    ]);
    if (progressResult.error) {
      progressError = progressResult.error;
    } else {
      progress = progressResult.data;
    }
    if (notesResult.error) {
      notesError = notesResult.error.message;
    } else {
      notes = notesResult.data.notes;
    }
  } else if (tab === "assistant") {
    const [runsResult, runResult] = await Promise.all([
      settle(listAgentRuns(notebook.id)),
      runId ? settle(getAgentRun(notebook.id, runId)) : Promise.resolve(null),
    ]);
    if (runsResult.error) {
      runsError = runsResult.error.message;
    } else {
      runs = runsResult.data;
    }
    if (runResult) {
      if (runResult.error) {
        selectedRunError = runResult.error.message;
      } else {
        selectedRun = runResult.data;
      }
    }
  }

  // A tab read that hit a 401 means the session expired mid-page: re-authenticate.
  const unauthorized = [quizzesError, selectedQuizError, reviewError, progressError].find(
    (error) => error?.status === 401,
  );
  if (unauthorized) {
    redirect(`/login?next=${encodeURIComponent(selfPath)}`);
  }

  const selectedQuizHref = `${retryHref}&quiz=${encodeURIComponent(quizId ?? "")}`;

  return (
    <div className="page">
      <Masthead auth={authState} current="library" />

      <main id="main">
        <header className="workspace-head">
          <Link className="back-link" href="/">
            <ArrowLeftIcon />
            Back to library
          </Link>
          <div className="workspace-title-row">
            <h1 className="workspace-title">{notebook.title}</h1>
            {provider ? (
              <Stamp tone={provider.name === "demo" ? "warn" : "neutral"}>
                {providerStampLabel(provider)}
              </Stamp>
            ) : null}
          </div>
          <p className="workspace-meta">
            <span>{sourceLabel(notebook.source_count)}</span>
            <span className="meta-sep" aria-hidden="true">
              ·
            </span>
            <span>Updated {formatDate(notebook.updated_at)}</span>
            {provider ? (
              <>
                <span className="meta-sep" aria-hidden="true">
                  ·
                </span>
                <span>{providerHeaderNote(provider)}</span>
              </>
            ) : null}
          </p>
          <StudyTabs notebookId={notebook.id} active={tab} />
        </header>

        {tab === "library" ? (
          <div className="workspace-grid">
            <section className="panel sources-panel" aria-labelledby="sources-heading">
              <div className="panel-head">
                <h2 id="sources-heading">Sources</h2>
                <Stamp tone={readiness.tone}>{readiness.label}</Stamp>
              </div>
              <p className="panel-intro">
                Add Markdown notes, plain text, or a public URL. Sources are chunked and embedded
                as they arrive.
              </p>

              <SourceForm notebookId={notebook.id} />

              <h3 className="source-list-heading">In This Notebook</h3>
              <SourceList sources={notebook.sources} />
            </section>

            <section className="panel ask-panel" aria-labelledby="ask-heading">
              <div className="panel-head">
                <h2 id="ask-heading">Ask</h2>
              </div>
              <ChatPanel notebookId={notebook.id} provider={provider} />
            </section>
          </div>
        ) : null}

        {tab === "quizzes" ? (
          selectedQuizError ? (
            <section className="panel" aria-labelledby="quiz-error-heading">
              <div className="panel-head">
                <div>
                  <p className="quiz-kicker">Quizzes</p>
                  <h2 id="quiz-error-heading">Quiz unavailable</h2>
                </div>
                <Link className="button button-quiet" href={notebookTabHref(notebook.id, "quizzes")}>
                  All quizzes
                </Link>
              </div>
              <FormError
                message={
                  selectedQuizError.status === 404
                    ? "This quiz was not found in this notebook. It may have been removed, or the link may be wrong."
                    : selectedQuizError.message
                }
              />
              <p className="panel-note">
                Open another quiz from the list, or retry this one.{" "}
                <a className="inline-link" href={selectedQuizHref}>
                  Retry this quiz
                </a>
              </p>
            </section>
          ) : quizzesError ? (
            <TabError heading="Quizzes" error={quizzesError} retryHref={retryHref}>
              The quiz list could not be loaded. Your sources and existing quizzes are unaffected.
            </TabError>
          ) : (
            <QuizzesView
              notebookId={notebook.id}
              quizzes={quizzes ?? []}
              selectedQuiz={selectedQuiz}
              readySources={readySources}
            />
          )
        ) : null}

        {tab === "review" ? (
          reviewError || !dueList || !allList ? (
            <TabError
              heading="Review"
              error={reviewError ?? new ApiError("StudyLoop could not load the review queue. Try again.", 500)}
              retryHref={retryHref}
            >
              The review queue could not be loaded. No ratings were changed.
            </TabError>
          ) : (
            <ReviewView notebookId={notebook.id} dueList={dueList} allList={allList} />
          )
        ) : null}

        {tab === "progress" ? (
          progressError || !progress ? (
            <TabError
              heading="Progress"
              error={
                progressError ?? new ApiError("StudyLoop could not load progress. Try again.", 500)
              }
              retryHref={retryHref}
            >
              Progress could not be loaded. No learning data was changed.
            </TabError>
          ) : (
            <ProgressView
              notebookId={notebook.id}
              progress={progress}
              notes={notes}
              notesError={notesError}
            />
          )
        ) : null}

        {tab === "assistant" ? (
          <AssistantView
            notebookId={notebook.id}
            provider={provider}
            runs={runs}
            runsError={runsError}
            selectedRunId={runId}
            selectedRun={selectedRun}
            selectedRunError={selectedRunError}
          />
        ) : null}
      </main>

      <SiteFooter />
    </div>
  );
}
