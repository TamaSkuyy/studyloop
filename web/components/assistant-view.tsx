import Link from "next/link";

import { AgentChat } from "@/components/agent-chat";
import { FormError } from "@/components/form-message";
import { RunTrace } from "@/components/run-trace";
import { Stamp } from "@/components/stamp";
import {
  agentStatus,
  formatDateTime,
  formatLatency,
  resultKindLabel,
} from "@/lib/format";
import type {
  AgentRunDetail,
  AgentRunSummary,
  ProviderInfo,
} from "@/lib/types";

/**
 * Assistant tab: study-assistant chat on the left, recorded run history on
 * the right, and the selected run's trace below. Selecting a run is a plain
 * URL parameter (`?run=`), so traces are bookmarkable and shareable.
 */
export function AssistantView({
  notebookId,
  provider,
  runs,
  runsError,
  selectedRunId,
  selectedRun,
  selectedRunError,
}: {
  notebookId: string;
  provider: ProviderInfo | null;
  runs: AgentRunSummary[] | null;
  runsError: string | null;
  selectedRunId: string | null;
  selectedRun: AgentRunDetail | null;
  selectedRunError: string | null;
}) {
  const base = `/notebooks/${encodeURIComponent(notebookId)}?tab=assistant`;
  const runList = runs ?? [];

  return (
    <div className="assistant-view">
      <div className="assistant-grid">
        <section className="panel" aria-labelledby="assistant-heading">
          <div className="panel-head">
            <div>
              <h2 id="assistant-heading">Study assistant</h2>
            </div>
            <Stamp tone="neutral">Agent</Stamp>
          </div>
          <p className="panel-note">
            One request runs one recorded agent loop over your ready sources. It can answer with
            citations, create a quiz or flashcards, plan a review, or write a note. It never
            rates flashcards or changes mastery by itself — those follow only from your own
            submissions.
          </p>
          <AgentChat notebookId={notebookId} provider={provider} />
        </section>

        <section className="panel" aria-labelledby="run-history-heading">
          <h2 id="run-history-heading">Run history</h2>
          <p className="panel-note">
            The newest 20 recorded runs in this notebook. Select a run to inspect its status,
            steps, tool calls, tokens, latency, cost (when a price table is configured), and any
            recorded side effect.
          </p>
          {runsError ? (
            <>
              <FormError message={runsError} />
              <p className="panel-note">
                The assistant still works. Reload the tab to retry the history.
              </p>
            </>
          ) : runList.length === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No agent runs yet</p>
              <p className="empty-body">
                Send a message in the study assistant — ask a question about your sources, or ask
                it to create a quiz, make flashcards, plan a review, or write a note. Every reply
                is recorded here.
              </p>
            </div>
          ) : (
            <ul className="run-list">
              {runList.map((run) => {
                const badge = agentStatus(run.status);
                const selected = run.id === selectedRunId;
                return (
                  <li key={run.id}>
                    <Link
                      className={selected ? "run-link run-link-active" : "run-link"}
                      href={`${base}&run=${encodeURIComponent(run.id)}#run-trace`}
                      aria-current={selected ? "true" : undefined}
                    >
                      <span className="run-link-head">
                        <Stamp tone={badge.tone}>{badge.label}</Stamp>
                        <span className="run-kind">{resultKindLabel(run.result_kind)}</span>
                      </span>
                      <span className="run-link-meta">
                        <code title={run.id}>{run.id.slice(0, 8)}…</code> ·{" "}
                        {formatDateTime(run.started_at)} · {run.step_count}{" "}
                        {run.step_count === 1 ? "step" : "steps"} · {run.tool_call_count}{" "}
                        {run.tool_call_count === 1 ? "tool call" : "tool calls"} ·{" "}
                        {formatLatency(run.latency_ms)}
                      </span>
                      {run.error_code ? (
                        <span className="run-link-error">
                          Error code: <code>{run.error_code}</code>
                        </span>
                      ) : null}
                    </Link>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>

      {selectedRunId ? (
        selectedRun ? (
          <RunTrace run={selectedRun} closeHref={base} />
        ) : (
          <section
            className="panel trace-panel"
            id="run-trace"
            aria-labelledby="run-trace-heading"
          >
            <div className="panel-head">
              <div>
                <p className="quiz-kicker">Study assistant</p>
                <h2 id="run-trace-heading">Run trace</h2>
              </div>
              <Link className="button button-quiet" href={base}>
                Close trace
              </Link>
            </div>
            <FormError message={selectedRunError ?? "Run trace unavailable."} />
            <p className="panel-note">
              The run may be missing or belong to another notebook. Choose another run from the
              history, or{" "}
              <a
                className="inline-link"
                href={`${base}&run=${encodeURIComponent(selectedRunId)}#run-trace`}
              >
                retry loading this trace
              </a>
              .
            </p>
          </section>
        )
      ) : null}
    </div>
  );
}
