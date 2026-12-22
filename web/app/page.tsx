type Health = {
  status: string;
  version?: string;
  checks?: { database?: string };
};

type ApiState =
  | { reachable: true; httpStatus: number; health: Health }
  | { reachable: false };

async function getHealth(): Promise<ApiState> {
  const apiUrl = (process.env.API_URL ?? "http://127.0.0.1:8100").replace(/\/+$/, "");
  try {
    const response = await fetch(`${apiUrl}/api/health`, {
      cache: "no-store",
      // Slightly longer than the API's 3s database timeout so a degraded
      // readiness response is shown as "Degraded", not "API unreachable".
      signal: AbortSignal.timeout(5000),
    });
    const body: unknown = await response.json().catch(() => null);
    if (body && typeof body === "object" && typeof (body as Health).status === "string") {
      return {
        reachable: true,
        httpStatus: response.status,
        health: body as Health,
      };
    }
    return { reachable: true, httpStatus: response.status, health: { status: "unknown" } };
  } catch {
    return { reachable: false };
  }
}

export const dynamic = "force-dynamic";

function Badge({ tone, children }: { tone: "ok" | "warn" | "error"; children: string }) {
  return (
    <span className={`badge badge-${tone}`}>
      <span className="badge-dot" aria-hidden="true" />
      {children}
    </span>
  );
}

export default async function HomePage() {
  const api = await getHealth();

  const apiOk = api.reachable && api.httpStatus === 200;
  const dbOk = api.reachable && api.health.checks?.database === "ok";
  const overall = apiOk && dbOk ? "healthy" : api.reachable ? "degraded" : "unreachable";

  const apiTone = apiOk ? "ok" : api.reachable ? "warn" : "error";
  const dbTone = dbOk ? "ok" : api.reachable ? "warn" : "error";

  return (
    <div className="page">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 32 32" width="28" height="28">
              <rect className="brand-seal" width="32" height="32" rx="5" />
              <text className="brand-serif" x="16" y="22.5" textAnchor="middle">
                S
              </text>
            </svg>
          </span>
          <span className="brand-name">StudyLoop</span>
        </div>
        <span className="milestone">M0 · Foundation</span>
      </header>

      <main id="main">
        <section className="hero" aria-labelledby="hero-heading">
          <p className="eyebrow">Self-Hosted Study Workspace</p>
          <h1 id="hero-heading">
            Study, with the{" "}
            <span className="hero-em">
              <em>evidence in view.</em>
            </span>
          </h1>
          <p className="lede">
            Turn your own documents into cited answers, active-recall practice, and spaced
            review — with a bounded study agent that shows its work. Built in the open,
            measured before it is tuned, and small enough to run on a laptop.
          </p>
        </section>

        <section className="status-grid" aria-labelledby="stack-status-heading">
          <div className="panel status-panel">
            <div className="panel-head">
              <h2 id="stack-status-heading">Stack Status</h2>
              {overall === "healthy" && <Badge tone="ok">All systems nominal</Badge>}
              {overall === "degraded" && <Badge tone="warn">Degraded</Badge>}
              {overall === "unreachable" && <Badge tone="error">API unreachable</Badge>}
            </div>

            <ul className="status-list">
              <li>
                <div>
                  <span className="status-name">Web</span>
                  <span className="status-detail">Next.js server rendering this page</span>
                </div>
                <Badge tone="ok">Running</Badge>
              </li>
              <li>
                <div>
                  <span className="status-name">API</span>
                  <span className="status-detail">
                    {api.reachable
                      ? `FastAPI · HTTP ${api.httpStatus} · v${api.health.version ?? "?"}`
                      : "FastAPI · no answer from /api/health"}
                  </span>
                </div>
                <Badge tone={apiTone}>
                  {api.reachable ? (apiOk ? "Healthy" : "Degraded") : "Unreachable"}
                </Badge>
              </li>
              <li>
                <div>
                  <span className="status-name">Database</span>
                  <span className="status-detail">
                    Postgres 17 + pgvector ·{" "}
                    {api.reachable
                      ? `readiness check: ${api.health.checks?.database ?? "unknown"}`
                      : "status unknown while the API is unreachable"}
                  </span>
                </div>
                <Badge tone={dbTone}>
                  {dbOk ? "Connected" : api.reachable ? "Check failed" : "Unknown"}
                </Badge>
              </li>
            </ul>

            <p className="panel-note">
              This page is the M0 vertical slice: browser → Next.js server component → FastAPI →
              Postgres. Health is checked live on every request; no result is cached.
            </p>
          </div>

          <aside className="panel note-panel" aria-label="Milestone notes">
            <p className="note-label">What This Milestone Is</p>
            <p className="note-body">
              A skeleton with contracts: Compose stack, append-only database migrations, a
              working health path, and the written rules for retrieval, evaluation, and the
              study agent.
            </p>
            <div className="note-rule" aria-hidden="true" />
            <p className="note-label">What It Is Not Yet</p>
            <p className="note-body">
              There are no model calls, uploads, or quizzes here. Those land in M1 and M2 in
              that order — evaluation first, then the study loop.
            </p>
          </aside>
        </section>

        <section className="columns" aria-label="Milestone detail">
          <article className="panel">
            <p className="card-kicker">Shipped in M0</p>
            <h3>Foundation</h3>
            <ul className="ticks">
              <li>Docker Compose: web, api, db with healthchecks and memory limits</li>
              <li>Schema: notebooks, sources, chunks, chunk_embeddings (pgvector)</li>
              <li>Idempotent migration runner, run at API start</li>
              <li>Liveness + readiness endpoints with graceful DB degradation</li>
              <li>Offline tests, ruff, TypeScript typecheck, production web build</li>
              <li>
                Contracts: ROADMAP, AGENTS, ARCHITECTURE, AGENT (study harness), EVALUATION
              </li>
            </ul>
          </article>

          <article className="panel">
            <p className="card-kicker">Up Next · M1</p>
            <h3>Grounded Retrieval + Evaluation</h3>
            <ul className="steps">
              <li>
                <span className="step-index">01</span>
                <div>
                  <strong>Ingest Sources</strong>
                  <p>Markdown/TXT and URLs, chunked and embedded through one provider boundary.</p>
                </div>
              </li>
              <li>
                <span className="step-index">02</span>
                <div>
                  <strong>Hybrid Retrieval</strong>
                  <p>pgvector cosine + Postgres full-text, fused with reciprocal rank fusion.</p>
                </div>
              </li>
              <li>
                <span className="step-index">03</span>
                <div>
                  <strong>Cited Answers That Refuse</strong>
                  <p>Every citation validated server-side; missing evidence is a first-class answer.</p>
                </div>
              </li>
              <li>
                <span className="step-index">04</span>
                <div>
                  <strong>Golden-Set Evaluation</strong>
                  <p>Recall@k, MRR, grounding, refusal rate, latency and cost — with configs.</p>
                </div>
              </li>
            </ul>
          </article>
        </section>
      </main>

      <footer>
        <p>
          StudyLoop is a single-user, local-first project. Provider keys stay server-side and are
          never sent to this page.
        </p>
        <p className="footer-meta">
          Read <code>README.md</code>, <code>ROADMAP.md</code>, and <code>docs/</code> in the
          repository for the full contracts and run commands.
        </p>
        <p className="colophon">
          <span className="swatches" aria-hidden="true">
            <span className="swatch swatch-accent" />
            <span className="swatch swatch-paper" />
            <span className="swatch swatch-ink" />
            <span className="swatch swatch-ivory" />
            <span className="swatch swatch-ok" />
            <span className="swatch swatch-amber" />
          </span>
          <span>
            Palette after Wada Sanzo, <cite>A Dictionary of Color Combinations</cite> (1933–34):
            Carmine Red, Sulpher Yellow, Black, Ivory Buff, Dusky Green, Hay&apos;s Russet.
          </span>
        </p>
      </footer>
    </div>
  );
}
