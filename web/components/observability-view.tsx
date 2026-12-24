import Link from "next/link";

import { Stamp } from "@/components/stamp";
import {
  agentStatus,
  formatCost,
  formatDateTime,
  formatInteger,
  formatLatency,
  formatTokenSplit,
  formatUsdAmount,
  formatWindowHours,
  percentLabel,
  resultKindLabel,
} from "@/lib/format";
import type {
  AgentResultKind,
  AgentRunStatus,
  AuthState,
  ObservabilitySummary,
} from "@/lib/types";

/**
 * M3 observability dashboard (spec §5 / §8). Server-rendered presentational
 * view: the page owns auth + fetching, this file owns layout and wording.
 *
 * Privacy: this view renders aggregate counts, short query previews, and
 * recent run/error metadata only. It never renders access codes, session
 * tokens, provider keys, or request bodies. Cost is shown only when the API
 * reports `cost_available`; otherwise the honest phrase "cost unavailable —
 * no price table" is used instead of an invented zero.
 */

const WINDOWS = [
  { hours: 24, label: "24 hours" },
  { hours: 72, label: "3 days" },
  { hours: 168, label: "7 days" },
] as const;

function windowHref(hours: number): string {
  return hours === 24 ? "/observability" : `/observability?hours=${hours}`;
}

function measuredCostLabel(costUsd: number | null, costAvailable: boolean): string {
  if (!costAvailable || costUsd === null || !Number.isFinite(costUsd)) {
    return "cost unavailable — no price table";
  }
  return formatUsdAmount(costUsd);
}

/**
 * Card value for measured cost. `formatCost` already returns the honest
 * phrase for a null cost; `cost_available=false` forces it even if a backend
 * reports a placeholder zero.
 */
function costValue(costUsd: number | null, costAvailable: boolean): string {
  return costAvailable ? formatCost(costUsd) : "cost unavailable — no price table";
}

function usageTone(ratio: number): "ok" | "warn" | "error" {
  if (ratio >= 1) {
    return "error";
  }
  if (ratio >= 0.8) {
    return "warn";
  }
  return "ok";
}

/**
 * Text-labelled usage meter against a daily limit. The percentage and the
 * "used of limit" text are always visible; the bar is a secondary cue.
 * Renders nothing when no positive limit is configured.
 */
function LimitMeter({
  used,
  limit,
  unit,
}: {
  used: number;
  limit: number;
  unit: string;
}) {
  if (!Number.isFinite(limit) || limit <= 0) {
    return null;
  }
  const safeUsed = Number.isFinite(used) ? Math.max(0, used) : 0;
  const ratio = safeUsed / limit;
  const tone = usageTone(ratio);
  const width = Math.min(100, Math.max(0, ratio * 100));
  return (
    <div
      className="obs-meter"
      role="meter"
      aria-valuemin={0}
      aria-valuemax={limit}
      aria-valuenow={Math.min(safeUsed, limit)}
      aria-valuetext={`${formatInteger(safeUsed)} of ${formatInteger(limit)} ${unit} used`}
    >
      <span
        className={`obs-meter-fill obs-meter-fill-${tone}`}
        style={{ width: `${width}%` }}
        aria-hidden="true"
      />
    </div>
  );
}

export function ObservabilityView({
  summary,
  hours,
  authState,
}: {
  summary: ObservabilitySummary;
  hours: number;
  authState: AuthState;
}) {
  const { provider, requests, provider_usage, agent, retrieval, today, recent_errors } = summary;
  const { recent_runs, recent_retrievals } = summary;
  const limits = today.limits;
  const windowLabel = formatWindowHours(summary.window_hours || hours);
  // Same rule as `isDemoProvider` (lib/format), applied to the dashboard's
  // narrower provider shape; the local provider runs without an API key.
  const localProvider = provider.name === "demo";

  const tokenLimitConfigured = Number.isFinite(limits.daily_token_limit) && limits.daily_token_limit > 0;
  const requestLimitConfigured =
    Number.isFinite(limits.daily_request_limit) && limits.daily_request_limit > 0;
  const spendMeter =
    today.cost_available &&
    today.estimated_cost_usd !== null &&
    Number.isFinite(limits.spend_cap_usd) &&
    limits.spend_cap_usd > 0;

  return (
    <div className="obs-stack">
      <section className="workspace-head" aria-labelledby="observability-heading">
        <p className="eyebrow">Trust &amp; Observability</p>
        <div className="workspace-title-row">
          <h1 id="observability-heading" className="workspace-title">
            Observability
          </h1>
          <Stamp tone={localProvider ? "neutral" : "ok"}>
            {localProvider ? "Local provider" : provider.name}
          </Stamp>
          <Stamp tone={authState.authEnabled ? "ok" : "neutral"}>
            {authState.authEnabled ? "Auth enabled" : "Auth disabled"}
          </Stamp>
        </div>
        <p className="workspace-meta">
          <span>
            Provider: <strong>{localProvider ? "Local provider" : provider.name}</strong> · chat{" "}
            <code>{provider.chat_model}</code> · embeddings{" "}
            <code>{provider.embedding_model}</code>
          </span>
          <span>Window: {windowLabel}</span>
          <span>Snapshot: {formatDateTime(summary.generated_at)}</span>
          <span>
            {summary.auth.enabled
              ? "Signed-in operators only. Access codes, session tokens, and provider keys are never shown here."
              : "Auth is disabled on this stack; the dashboard is open to anyone who can reach it."}
          </span>
        </p>

        <nav className="window-tabs" aria-label="Dashboard window">
          {WINDOWS.map((option) => (
            <Link
              key={option.hours}
              className="window-tab"
              href={windowHref(option.hours)}
              aria-current={option.hours === hours ? "page" : undefined}
            >
              {option.label}
            </Link>
          ))}
        </nav>
      </section>

      {/* Today vs limits */}
      <section className="panel" aria-labelledby="obs-today-heading">
        <div className="panel-head">
          <h2 id="obs-today-heading">Today against limits</h2>
          <span className="panel-meta">UTC day · caps from operator config</span>
        </div>
        <p className="panel-note">
          Counts reset at UTC midnight. Limits are set by the operator; reaching a daily cap blocks
          further provider calls until the next day, while rate limits below apply per minute.
        </p>

        <div className="stat-grid">
          <div className="stat-card">
            <p className="stat-label">Provider calls today</p>
            <p className="stat-value">{formatInteger(today.provider_calls)}</p>
            <p className="stat-note">
              {requestLimitConfigured
                ? `of ${formatInteger(limits.daily_request_limit)} daily request limit`
                : "no daily request limit configured"}
            </p>
            {requestLimitConfigured ? (
              <LimitMeter used={today.provider_calls} limit={limits.daily_request_limit} unit="calls" />
            ) : null}
          </div>

          <div className="stat-card">
            <p className="stat-label">Tokens today</p>
            <p className="stat-value">{formatInteger(today.total_tokens)}</p>
            <p className="stat-note">
              {tokenLimitConfigured
                ? `of ${formatInteger(limits.daily_token_limit)} daily token limit`
                : "no daily token limit configured"}
            </p>
            {tokenLimitConfigured ? (
              <LimitMeter used={today.total_tokens} limit={limits.daily_token_limit} unit="tokens" />
            ) : null}
          </div>

          <div className="stat-card">
            <p className="stat-label">Estimated spend today</p>
            <p
              className={
                today.cost_available ? "stat-value" : "stat-value stat-value-small"
              }
            >
              {today.cost_available
                ? measuredCostLabel(today.estimated_cost_usd, true)
                : "cost unavailable — no price table"}
            </p>
            <p className="stat-note">
              {today.cost_available
                ? `Spend cap ${formatUsdAmount(limits.spend_cap_usd)} · estimated from configured prices`
                : `Spend cap ${formatUsdAmount(limits.spend_cap_usd)} · no price table is configured, so spend cannot be measured or checked`}
            </p>
            {spendMeter && today.estimated_cost_usd !== null ? (
              <LimitMeter
                used={today.estimated_cost_usd}
                limit={limits.spend_cap_usd}
                unit="USD"
              />
            ) : null}
          </div>
        </div>

        <dl className="obs-limit-list" aria-label="Configured limits">
          <div className="obs-limit">
            <dt>Daily request limit</dt>
            <dd>{formatInteger(limits.daily_request_limit)} provider calls</dd>
          </div>
          <div className="obs-limit">
            <dt>Daily token limit</dt>
            <dd>{formatInteger(limits.daily_token_limit)} tokens</dd>
          </div>
          <div className="obs-limit">
            <dt>Daily spend cap</dt>
            <dd>{formatUsdAmount(limits.spend_cap_usd)} (enforced only when a price table is configured)</dd>
          </div>
          <div className="obs-limit">
            <dt>Request rate limit</dt>
            <dd>{formatInteger(limits.rate_limit_requests_per_minute)} requests / minute</dd>
          </div>
          <div className="obs-limit">
            <dt>Heavy task rate limit</dt>
            <dd>{formatInteger(limits.rate_limit_heavy_per_minute)} requests / minute</dd>
          </div>
        </dl>
      </section>

      {/* Requests + retrieval */}
      <div className="obs-two-col">
        <section className="panel" aria-labelledby="obs-requests-heading">
          <div className="panel-head">
            <h2 id="obs-requests-heading">Requests</h2>
            <span className="panel-meta">{windowLabel}</span>
          </div>
          <p className="panel-note">
            Every <code>/api/*</code> request in this window, including auth and health probes.
          </p>
          <div className="stat-grid">
            <div className="stat-card">
              <p className="stat-label">Total</p>
              <p className="stat-value">{formatInteger(requests.total)}</p>
              <p className="stat-note">API requests observed</p>
            </div>
            <div className="stat-card">
              <p className="stat-label">Errors</p>
              <p className="stat-value">{formatInteger(requests.errors)}</p>
              <p className="stat-note">server errors (status 5xx)</p>
            </div>
            <div className="stat-card">
              <p className="stat-label">Error rate</p>
              <p className="stat-value">{percentLabel(requests.error_rate)}</p>
              <p className="stat-note">
                {requests.total === 0 ? "no requests in this window" : "errors ÷ total requests"}
              </p>
            </div>
            <div className="stat-card">
              <p className="stat-label">Avg latency</p>
              <p className="stat-value">{formatLatency(requests.avg_latency_ms)}</p>
              <p className="stat-note">server-side request duration</p>
            </div>
          </div>
          {requests.total === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No requests recorded in this window</p>
              <p className="empty-body">
                Use the library or study assistant, then refresh this page to see traffic here.
              </p>
            </div>
          ) : null}
        </section>

        <section className="panel" aria-labelledby="obs-retrieval-heading">
          <div className="panel-head">
            <h2 id="obs-retrieval-heading">Retrieval</h2>
            <span className="panel-meta">{windowLabel}</span>
          </div>
          <p className="panel-note">
            Hybrid retrieval runs across notebook sources, recorded by grounded chat in a
            notebook&apos;s Library tab.
          </p>
          <div className="stat-grid">
            <div className="stat-card">
              <p className="stat-label">Retrieval runs</p>
              <p className="stat-value">{formatInteger(retrieval.runs)}</p>
              <p className="stat-note">searches that returned candidate chunks</p>
            </div>
            <div className="stat-card">
              <p className="stat-label">Avg latency</p>
              <p className="stat-value">{formatLatency(retrieval.avg_latency_ms)}</p>
              <p className="stat-note">retrieval stage only</p>
            </div>
          </div>
          {retrieval.runs === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No retrieval runs in this window</p>
              <p className="empty-body">
                Ask a grounded question in a notebook&apos;s Library tab (Ask panel) to record
                retrieval activity.
              </p>
            </div>
          ) : null}
        </section>
      </div>

      {/* Provider usage */}
      <section className="panel" aria-labelledby="obs-provider-heading">
        <div className="panel-head">
          <h2 id="obs-provider-heading">Provider usage</h2>
          <span className="panel-meta">{windowLabel}</span>
        </div>
        <p className="panel-note">
          Calls that reached the provider adapter.{" "}
          {provider_usage.cost_available
            ? "Estimated cost is derived from the operator's configured per-token prices."
            : "No price table is configured, so cost is reported as unavailable rather than as an invented zero."}
        </p>
        <div className="stat-grid">
          <div className="stat-card">
            <p className="stat-label">Calls</p>
            <p className="stat-value">{formatInteger(provider_usage.calls)}</p>
            <p className="stat-note">successful provider completions</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Input tokens</p>
            <p className="stat-value">{formatInteger(provider_usage.input_tokens)}</p>
            <p className="stat-note">prompt tokens sent</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Output tokens</p>
            <p className="stat-value">{formatInteger(provider_usage.output_tokens)}</p>
            <p className="stat-note">completion tokens returned</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Total tokens</p>
            <p className="stat-value">{formatInteger(provider_usage.total_tokens)}</p>
            <p className="stat-note">input + output</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Estimated cost</p>
            <p
              className={
                provider_usage.cost_available ? "stat-value" : "stat-value stat-value-small"
              }
            >
              {costValue(provider_usage.estimated_cost_usd, provider_usage.cost_available)}
            </p>
            <p className="stat-note">
              {provider_usage.cost_available
                ? "estimated from configured prices"
                : "no price table configured"}
            </p>
          </div>
        </div>
        {provider_usage.calls === 0 ? (
          <div className="empty-state">
            <p className="empty-title">No provider calls in this window</p>
            <p className="empty-body">
              Provider usage appears after grounded chat, quiz generation, or the study assistant
              calls the provider adapter.
            </p>
          </div>
        ) : null}
      </section>

      {/* Study assistant */}
      <section className="panel" aria-labelledby="obs-agent-heading">
        <div className="panel-head">
          <h2 id="obs-agent-heading">Study assistant runs</h2>
          <span className="panel-meta">{windowLabel}</span>
        </div>
        <p className="panel-note">
          Every run of the study assistant: outcome, token use, latency, and cost when a price
          table is configured. Refused and budget-exceeded runs are expected outcomes, not outages.
        </p>
        <div className="stat-grid">
          <div className="stat-card">
            <p className="stat-label">Runs</p>
            <p className="stat-value">{formatInteger(agent.runs)}</p>
            <p className="stat-note">assistant runs recorded</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Completed</p>
            <p className="stat-value">{formatInteger(agent.completed)}</p>
            <p className="stat-note">finished with a validated result</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Refused</p>
            <p className="stat-value">{formatInteger(agent.refused)}</p>
            <p className="stat-note">insufficient evidence / out-of-scope</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Budget exceeded</p>
            <p className="stat-value">{formatInteger(agent.budget_exceeded)}</p>
            <p className="stat-note">stopped at the run budget</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Invalid output</p>
            <p className="stat-value">{formatInteger(agent.invalid_output)}</p>
            <p className="stat-note">failed contract validation</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Errors</p>
            <p className="stat-value">{formatInteger(agent.error)}</p>
            <p className="stat-note">unexpected run failures</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Avg latency</p>
            <p className="stat-value">{formatLatency(agent.avg_latency_ms)}</p>
            <p className="stat-note">end-to-end run duration</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Input tokens</p>
            <p className="stat-value">{formatInteger(agent.input_tokens)}</p>
            <p className="stat-note">across all runs</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Output tokens</p>
            <p className="stat-value">{formatInteger(agent.output_tokens)}</p>
            <p className="stat-note">across all runs</p>
          </div>
          <div className="stat-card">
            <p className="stat-label">Estimated cost</p>
            <p className={agent.cost_available ? "stat-value" : "stat-value stat-value-small"}>
              {costValue(agent.estimated_cost_usd, agent.cost_available)}
            </p>
            <p className="stat-note">
              {agent.cost_available ? "estimated from configured prices" : "no price table configured"}
            </p>
          </div>
        </div>
        {agent.runs === 0 ? (
          <div className="empty-state">
            <p className="empty-title">No study-assistant runs in this window</p>
            <p className="empty-body">
              Open a notebook&apos;s Assistant tab and ask it to plan a quiz or summarize your
              material; recorded runs appear here with their outcome and token use.
            </p>
          </div>
        ) : null}
      </section>

      {/* Recent errors + recent runs */}
      <div className="obs-two-col">
        <section className="panel" aria-labelledby="obs-errors-heading">
          <div className="panel-head">
            <h2 id="obs-errors-heading">Recent errors</h2>
            <span className="panel-meta">{windowLabel}</span>
          </div>
          <p className="panel-note">
            Server-side error metadata only — never request bodies, credentials, or provider
            secrets.
          </p>
          {recent_errors.length === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No errors recorded in this window</p>
              <p className="empty-body">
                A quiet dashboard is a good sign: only server errors (5xx) are listed here, with
                their route and error code. Client errors such as a wrong access code (401) or a
                rate limit (429) are answered in the moment and are not error rows.
              </p>
            </div>
          ) : (
            <ul className="obs-list">
              {recent_errors.map((item, index) => (
                <li className="obs-item" key={`${item.created_at}-${item.route}-${index}`}>
                  <div className="obs-item-head">
                    <span className="obs-item-time">{formatDateTime(item.created_at)}</span>
                    <span className="obs-item-tags">
                      <code className="obs-code">{item.route}</code>
                      <Stamp tone="error">HTTP {item.status}</Stamp>
                      {item.error_code ? <code className="obs-code">{item.error_code}</code> : null}
                    </span>
                  </div>
                  {item.message ? <p className="obs-message">{item.message}</p> : null}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="panel" aria-labelledby="obs-runs-heading">
          <div className="panel-head">
            <h2 id="obs-runs-heading">Recent runs</h2>
            <span className="panel-meta">{windowLabel}</span>
          </div>
          <p className="panel-note">
            Most recent study-assistant runs. Open a run in its notebook when the API includes the
            notebook reference.
          </p>
          {recent_runs.length === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No study-assistant runs in this window</p>
              <p className="empty-body">
                Runs appear here after the Assistant tab records a request in a notebook.
              </p>
            </div>
          ) : (
            <ul className="obs-list">
              {recent_runs.map((run) => {
                const status = agentStatus(run.status as AgentRunStatus);
                return (
                  <li className="obs-item" key={run.id}>
                    <div className="obs-item-head">
                      <span className="obs-item-time">{formatDateTime(run.created_at)}</span>
                      <span className="obs-item-tags">
                        <Stamp tone={status.tone}>{status.label}</Stamp>
                        {run.notebook_id ? (
                          <Link
                            className="obs-link"
                            href={`/notebooks/${encodeURIComponent(run.notebook_id)}?tab=assistant&run=${encodeURIComponent(run.id)}`}
                          >
                            Open in {run.notebook_title ?? "notebook"} assistant
                          </Link>
                        ) : null}
                      </span>
                    </div>
                    <p className="obs-item-meta">
                      {resultKindLabel(run.result_kind as AgentResultKind | null)} ·{" "}
                      <code>{run.model}</code> · {formatLatency(run.latency_ms)} ·{" "}
                      {formatTokenSplit(run.input_tokens, run.output_tokens)} ·{" "}
                      {formatCost(run.cost_usd)}
                    </p>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>

      {/* Recent retrievals */}
      <section className="panel" aria-labelledby="obs-retrievals-heading">
        <div className="panel-head">
          <h2 id="obs-retrievals-heading">Recent retrievals</h2>
          <span className="panel-meta">{windowLabel}</span>
        </div>
        <p className="panel-note">
          Short previews of recent retrieval queries and their latency. Full query text and
          conversation contents stay in the notebook.
        </p>
        {recent_retrievals.length === 0 ? (
          <div className="empty-state">
            <p className="empty-title">No retrieval runs in this window</p>
            <p className="empty-body">
              Retrieval runs are recorded when grounded chat (Library tab, Ask panel) searches a
              notebook&apos;s sources.
            </p>
          </div>
        ) : (
          <ul className="obs-list">
            {recent_retrievals.map((item) => (
              <li className="obs-item" key={item.id}>
                <div className="obs-item-head">
                  <span className="obs-item-time">{formatDateTime(item.created_at)}</span>
                  <span className="obs-item-tags">
                    <span className="obs-item-meta">{formatLatency(item.latency_ms)}</span>
                    {item.notebook_id ? (
                      <Link
                        className="obs-link"
                        href={`/notebooks/${encodeURIComponent(item.notebook_id)}?tab=library`}
                      >
                        Open {item.notebook_title ?? "notebook"}
                      </Link>
                    ) : null}
                  </span>
                </div>
                <p className="obs-message">&ldquo;{item.query_preview}&rdquo;</p>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* Reporting boundaries */}
      <section className="panel obs-privacy" aria-labelledby="obs-privacy-heading">
        <h2 id="obs-privacy-heading">Reporting boundaries</h2>
        <ul className="obs-boundaries">
          <li>
            This page shows aggregate counts, latencies, short query previews, and run/error
            metadata only. Access codes, session tokens, provider keys, and request bodies never
            appear here.
          </li>
          <li>
            Cost is reported only when the operator configures a price table. Without one, StudyLoop
            says <strong>cost unavailable — no price table</strong> instead of showing a zero that
            looks like free usage.
          </li>
          <li>
            Daily caps reset at UTC midnight; per-minute rate limits protect the API from bursts and
            are surfaced as 429 responses with a Retry-After hint.
          </li>
          <li>
            Only server errors (5xx) count as errors in the request totals and the recent-errors
            list. Client responses such as a wrong access code (401) or a rate limit (429) are
            answered in the moment and are not error rows — a zero error count is not a claim that
            no client request was rejected.
          </li>
        </ul>
      </section>
    </div>
  );
}
