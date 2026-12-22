import Link from "next/link";
import { notFound } from "next/navigation";

import { ApiErrorPanel } from "@/components/api-error-panel";
import { ChatPanel } from "@/components/chat-panel";
import { ArrowLeftIcon } from "@/components/icons";
import { Masthead } from "@/components/masthead";
import { SiteFooter } from "@/components/site-footer";
import { SourceForm } from "@/components/source-form";
import { SourceList } from "@/components/source-list";
import { Stamp } from "@/components/stamp";
import { ApiError, getMeta, getNotebook } from "@/lib/api";
import {
  formatDate,
  providerHeaderNote,
  providerStampLabel,
  sourceLabel,
  sourceReadiness,
} from "@/lib/format";
import type { Meta } from "@/lib/types";

export const dynamic = "force-dynamic";

type PageProps = {
  params: Promise<{ id: string }>;
};

function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) {
    return error;
  }
  console.error(
    "NotebookPage failed to load the notebook:",
    error instanceof Error ? error.message : "unknown error",
  );
  return new ApiError("StudyLoop could not load this notebook. Try again.", 500);
}

export default async function NotebookPage({ params }: PageProps) {
  const { id } = await params;

  // Fetch notebook detail and capability meta in parallel.
  const [notebookResult, metaResult] = await Promise.allSettled([
    getNotebook(id),
    getMeta(),
  ]);

  const meta: Meta | null = metaResult.status === "fulfilled" ? metaResult.value : null;

  if (notebookResult.status === "rejected") {
    const error = asApiError(notebookResult.reason);
    // 422 here means the route id is not a valid notebook id: treat it as missing.
    if (error.status === 404 || error.status === 422) {
      notFound();
    }
    return (
      <div className="page">
        <Masthead />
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

  return (
    <div className="page">
      <Masthead />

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
        </header>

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
      </main>

      <SiteFooter />
    </div>
  );
}
