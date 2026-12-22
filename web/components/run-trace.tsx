import Link from "next/link";

import { Stamp } from "@/components/stamp";
import {
  agentStatus,
  formatCost,
  formatDateTime,
  formatLatency,
  formatTokenSplit,
  resultKindLabel,
} from "@/lib/format";
import type { AgentRunDetail } from "@/lib/types";

/** Render a trace payload for a <pre>: strings stay verbatim, objects are pretty JSON. */
function jsonText(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (value === null || value === undefined) {
    return "—";
  }
  try {
    return JSON.stringify(value, null, 2) ?? String(value);
  } catch {
    return String(value);
  }
}

/** Non-empty side-effect markers (e.g. `{quiz_id}`) shown on write tool calls. */
function sideEffectText(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value === "string") {
    return value.trim() || null;
  }
  if (typeof value === "object") {
    if (Array.isArray(value)) {
      return value.length > 0 ? JSON.stringify(value) : null;
    }
    return Object.keys(value as Record<string, unknown>).length > 0
      ? JSON.stringify(value)
      : null;
  }
  return String(value);
}

function fallbackDescription(status: string): string | null {
  switch (status) {
    case "completed":
      return null;
    case "refused":
      return "The assistant refused because the sources did not support a grounded answer. No attempt, rating, or mastery change was recorded.";
    case "budget_exceeded":
      return "The run stopped at its step, tool-call, or token budget before finishing. Check the tool calls below for any write that already succeeded.";
    case "invalid_output":
      return "The model output failed validation, so no structured result was accepted. Review the error code and trace before retrying.";
    case "error":
      return "The run ended with an error before completing.";
    default:
      return "The run did not complete.";
  }
}

/**
 * Per-run trace disclosure: status, error, totals, ordered steps and tool
 * calls with arguments, bounded results, and side effects. Only recorded
 * data is shown; cost is reported only when the API provides it.
 */
export function RunTrace({
  run,
  closeHref,
}: {
  run: AgentRunDetail;
  closeHref?: string;
}) {
  const status = agentStatus(run.status);
  const fallback = fallbackDescription(run.status);

  return (
    <section className="panel trace-panel" id="run-trace" aria-labelledby="run-trace-heading">
      <div className="panel-head">
        <div>
          <p className="quiz-kicker">Study assistant</p>
          <h2 id="run-trace-heading">Run trace</h2>
        </div>
        <div className="trace-head-actions">
          <div className="stamp-row">
            <Stamp tone={status.tone}>{status.label}</Stamp>
            <Stamp tone="neutral">{resultKindLabel(run.result_kind)}</Stamp>
          </div>
          {closeHref ? (
            <Link className="button button-quiet button-small" href={closeHref}>
              Close trace
            </Link>
          ) : null}
        </div>
      </div>

      <p className="trace-id">
        Run <code title={run.id}>{run.id}</code>
      </p>

      {run.status !== "completed" || run.error_code || run.error_message ? (
        <div className="trace-error" role="note">
          <p className="feedback-label">Run outcome</p>
          {run.error_code ? (
            <p>
              Error code: <code>{run.error_code}</code>
            </p>
          ) : null}
          {run.error_message ? <p>{run.error_message}</p> : null}
          {fallback ? <p>{fallback}</p> : null}
        </div>
      ) : null}

      <dl className="trace-totals">
        <div>
          <dt>Steps</dt>
          <dd>{run.step_count}</dd>
        </div>
        <div>
          <dt>Tool calls</dt>
          <dd>{run.tool_call_count}</dd>
        </div>
        <div>
          <dt>Tokens</dt>
          <dd>{formatTokenSplit(run.input_tokens, run.output_tokens)}</dd>
        </div>
        <div>
          <dt>Latency</dt>
          <dd>{formatLatency(run.latency_ms)}</dd>
        </div>
        <div>
          <dt>Cost</dt>
          <dd>{formatCost(run.cost_usd)}</dd>
        </div>
      </dl>
      <p className="trace-meta">
        Model {run.model ?? "—"} · Prompt {run.prompt_version ?? "—"} · Started{" "}
        {formatDateTime(run.started_at)} · Finished {formatDateTime(run.finished_at)}
      </p>

      <div className="trace-section">
        <h3 className="trace-heading">Steps</h3>
        {run.steps.length === 0 ? (
          <p className="panel-note">No steps were recorded for this run.</p>
        ) : (
          <ol className="trace-steps">
            {run.steps.map((step) => (
              <li key={step.id} className="trace-step">
                <div className="trace-row-head">
                  <span className="trace-index">Step {step.step_index + 1}</span>
                  <Stamp tone="neutral">{step.kind}</Stamp>
                  {step.tool_call_id ? (
                    <code className="trace-code" title={step.tool_call_id}>
                      {step.tool_call_id.slice(0, 8)}…
                    </code>
                  ) : null}
                  <span className="trace-metrics">
                    {formatLatency(step.latency_ms)}
                    {step.input_tokens !== null || step.output_tokens !== null
                      ? ` · ${formatTokenSplit(step.input_tokens ?? 0, step.output_tokens ?? 0)}`
                      : ""}
                  </span>
                </div>
                <details className="trace-details">
                  <summary>Step payload</summary>
                  <pre className="trace-json">{jsonText(step.payload)}</pre>
                </details>
              </li>
            ))}
          </ol>
        )}
      </div>

      <div className="trace-section">
        <h3 className="trace-heading">Tool calls</h3>
        {run.tool_calls.length === 0 ? (
          <p className="panel-note">No tool calls were made in this run.</p>
        ) : (
          <ol className="trace-toolcalls">
            {run.tool_calls.map((call) => {
              const sideEffect = sideEffectText(call.side_effect);
              return (
                <li key={call.id} className="trace-toolcall">
                  <div className="trace-row-head">
                    <code className="trace-tool-name">{call.tool_name}</code>
                    <Stamp tone={call.status === "ok" ? "ok" : "error"}>
                      {call.status === "ok" ? "OK" : "Error"}
                    </Stamp>
                    {call.error_code ? <code className="trace-error-code">{call.error_code}</code> : null}
                    <span className="trace-metrics">
                      Step {call.step_index + 1} · {formatLatency(call.latency_ms)}
                    </span>
                  </div>
                  {sideEffect ? (
                    <p className="trace-side-effect">
                      <span className="feedback-label">Side effect</span>{" "}
                      <code>{sideEffect}</code>
                    </p>
                  ) : null}
                  <details className="trace-details">
                    <summary>Arguments and result</summary>
                    <div className="trace-detail-grid">
                      <div>
                        <p className="feedback-label">Arguments</p>
                        <pre className="trace-json">{jsonText(call.arguments)}</pre>
                      </div>
                      <div>
                        <p className="feedback-label">Result summary</p>
                        <pre className="trace-json">{jsonText(call.result_summary)}</pre>
                      </div>
                    </div>
                  </details>
                </li>
              );
            })}
          </ol>
        )}
      </div>

      <p className="trace-note">
        Trace payloads are bounded summaries recorded by the server; hidden model reasoning is
        never stored, and tool arguments are redacted before display.
      </p>
    </section>
  );
}
