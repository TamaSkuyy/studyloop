# Architecture

Status: **M0 foundation is implemented** (health vertical, schema, Compose).
Sections marked *planned* describe agreed direction for M1/M2; they are not
built yet and may change when evidence from evaluation demands it.

## 1. Context and constraints

StudyLoop is a single-user, self-hosted study workspace. The learner adds
sources, asks grounded questions, turns material into quizzes and flashcards,
and reviews on a spaced schedule. A bounded study agent sits beside the learner
with typed tools over the same data.

Hard constraints that shape the design:

- **Hardware.** A 7.5 GiB, 4-core laptop with no GPU. No local inference; no
  heavy infrastructure (no Elasticsearch, Redis, or hosted vector database for
  now). Container memory is capped in Compose and measured before adding
  services.
- **Keys.** Bring your own provider key. Keys stay server-side in `.env`; the
  browser and database never see them. Provider calls go through one
  OpenAI-compatible adapter boundary so providers/models can be swapped and
  recorded in traces and eval reports.
- **Trust.** Uploaded documents and fetched pages are untrusted data. The
  browser is untrusted input. Citations are validated on the server, not
  trusted from the model.
- **Local-first single-user.** No auth, accounts, or public binding until the
  M3 demo hardening. Host ports bind `127.0.0.1`.

## 2. System overview

```
 Browser (single user)
     │  HTTP, localhost
     ▼
 ┌─────────────────────────────┐     ┌──────────────────────────────┐
 │ web  (Next.js, :3000→3100)  │────▶│ api  (FastAPI, :8000→8100)   │
 │ SSR status / future UI      │     │ health, ingest, retrieval,   │
 └─────────────────────────────┘     │ chat, agent loop (M1/M2)     │
                                     └───────┬──────────────┬───────┘
                                             │              │ HTTPS
                                             ▼              ▼
                                     ┌──────────────┐  ┌──────────────────┐
                                     │ db           │  │ provider adapter │
                                     │ Postgres 17  │  │ OpenAI-compatible│
                                     │ + pgvector   │  │ (BYO API key)    │
                                     └──────────────┘  └──────────────────┘
```

- **web** — Next.js 16 App Router, TypeScript strict. Server components by
  default. In M0 it renders one status page and fetches the API health endpoint
  server-side (`API_URL`, default `http://127.0.0.1:8100`). Browser code never
  receives provider credentials.
- **api** — FastAPI on Python 3.12. In M0 it exposes liveness/readiness and runs
  migrations at container start. It owns all provider calls, validation, and
  state transitions.
- **db** — Postgres 17 with pgvector. One datastore for relational state,
  vectors, and full-text search. No separate vector database.
- **worker** — *not present in M0*. Ingestion stays synchronous while documents
  are small. Add a worker only when a measured request path blocks too long.
- **provider adapter** — *planned M1*. One module owns chat-completion and
  embedding calls, timeouts, retries, and usage accounting.

Request paths:

1. **M0 health.** Browser → web SSR `GET /` → server-side `GET {API_URL}/api/health`
   → API pings Postgres. Web renders API/DB status; an API or DB outage still
   renders the page with a degraded state.
2. **M1 grounded chat (planned).** Browser → `POST /api/notebooks/{id}/chat` →
   retrieve chunks (vector + lexical) → prompt with delimited evidence → provider
   → server validates citations → persist message + cited chunk IDs → response.
3. **M2 study agent (planned).** Same entry point with agent mode: a bounded
   tool loop (`docs/AGENT.md`) produces a final structured answer, tool calls,
   and trace rows. Server validates citations and tool invariants before
   responding.

## 3. Data model

### 3.1 Implemented in M0 (`backend/migrations/0001_init.sql`)

Extension: `vector` (pgvector).

| Table | Columns | Notes |
| --- | --- | --- |
| `schema_migrations` | `version text PK`, `applied_at timestamptz` | Created by the migration runner itself. |
| `notebooks` | `id uuid PK` (gen_random_uuid), `title text NOT NULL`, `created_at`, `updated_at` | A study workspace; the scope for sources, retrieval, and chat. |
| `sources` | `id uuid PK`, `notebook_id uuid FK→notebooks ON DELETE CASCADE`, `kind text` (`md`/`txt`/`pdf`/`url`), `title text`, `origin text`, `sha256 text`, `status text` (`pending`/`processing`/`ready`/`failed`, default `pending`), `error text`, `metadata jsonb` (default `{}`), `created_at`, `updated_at` | Metadata and lifecycle of one input document. `origin` is a filename or URL as supplied; it is never treated as an instruction. |
| `chunks` | `id uuid PK`, `source_id uuid FK→sources CASCADE`, `notebook_id uuid FK→notebooks CASCADE`, `ordinal int NOT NULL ≥ 0`, `text text NOT NULL`, `heading text`, `tsv tsvector` generated always as `to_tsvector('simple', text)` stored, `created_at`; unique `(source_id, ordinal)` | Retrieval unit. `notebook_id` is denormalized so retrieval filters by notebook without a join. The generated `tsv` column cannot drift from `text`; `simple` avoids English stemming assumptions (multilingual + technical terms). GIN index on `tsv`, btree on FKs. |
| `chunk_embeddings` | `chunk_id uuid FK→chunks CASCADE`, `model text`, `dimensions int > 0`, `embedding vector` (untyped), `created_at`; PK `(chunk_id, model)` | One row per chunk/model pair. Untyped `vector` lets the embedding model change; the dimension is recorded and checked by the embedding code. An ANN index is deliberately deferred until chunk counts and latency justify it. |

Design notes:

- **Exact cosine scan first.** With a small personal corpus, an exact scan over
  one model's embeddings is accurate and fast, and there is no index parameter
  to tune. Adding HNSW/ivfflat is an M1+ experiment driven by measured latency,
  not a default.
- **Lexical search uses generated `tsv`.** Hybrid retrieval combines vector
  ranking with Postgres full-text ranking using reciprocal rank fusion.
- **UUIDs** avoid exposing sequence counts and make IDs portable across
  notebooks/sources.
- **Cascades** express ownership: deleting a notebook removes its sources,
  chunks, and embeddings.

### 3.2 Planned tables (M1/M2 — not created yet)

Exact shapes are settled in the milestone that adds them, with a migration and
an update to this section. Direction only:

- M1: `conversations`, `messages` (role, content, citations as validated chunk
  IDs, model, prompt version, timings, usage), `retrieval_runs` (query, config,
  retrieved chunk IDs and ranks/scores) for tracing and evals.
- M2: `quizzes`, `quiz_questions`, `quiz_options`, `attempts`, `concepts`,
  `concept_mastery`, `flashcards`, `reviews` (FSRS state and rating history),
  `notes`, `agent_runs`, `agent_steps`, `tool_calls`.

### 3.3 Migration policy

- SQL files in `backend/migrations/` are append-only, named
  `000N_description.sql`, applied in filename order.
- `python -m app.migrate` (also run at API container start) takes a Postgres
  advisory lock, creates `schema_migrations` if needed, applies each pending
  file in one transaction, and records its version. It is idempotent and safe
  to rerun.
- An applied migration is never edited; fix forward with a new file. The schema
  in this document is updated in the same change.

## 4. Backend structure and boundaries

```
backend/
  app/
    config.py      pydantic-settings; reads .env in repo root when present,
                   environment wins; exposes database_url, api_port
    db.py          Database(psycopg AsyncConnectionPool); open/close/ping
    main.py        create_app(settings=None); lifespan; routers
    api/health.py  GET /api/health/live, GET /api/health
    migrate.py     migration runner (python -m app.migrate)
    agent/         reserved: M2 study harness (docs/AGENT.md)
  migrations/      append-only SQL
  tests/           offline unit tests; integration tests gated by env var
```

Planned M1 additions (each a bounded module, not a layer):

- `providers/` — the only place that calls an LLM/embedding endpoint. Chat and
  embedding clients, retries with limits, timeout, usage accounting. No
  vendor-specific calls elsewhere.
- `rag/` — extraction, chunking, embedding batch, hybrid retrieval, reciprocal
  rank fusion, citation validation helpers.
- `api/` — notebooks, sources, chat endpoints; route handlers stay thin and
  delegate to `rag/` and `providers/`.

Health contract (implemented):

- `GET /api/health/live` → `200 {"status": "ok"}` — process is alive; does not
  touch the database.
- `GET /api/health` → `200 {"status": "ok", "version": "0.1.0", "checks": {"database": "ok"}}`
  when the database answers `SELECT 1`; `503 {"status": "degraded", "version": "0.1.0", "checks": {"database": "error"}}`
  when it does not. The readiness endpoint never leaks the database URL or
  credentials.

Error handling direction: status codes are meaningful (400 invalid input, 404
missing resource, 409 conflict, 413 too large, 422 validation, 503 dependency
unavailable). Provider failures fail closed; no answer is returned as grounded
if validation did not complete. Detailed failure messages stay in server logs
and traces, not in responses.

## 5. Frontend structure

```
web/
  app/layout.tsx       metadata, shell
  app/page.tsx         M0 status page (SSR health check)
  app/globals.css      design tokens and layout
  next.config.ts       output: "standalone"
```

- Server components fetch the API; `API_URL` is a runtime env var in Compose
  (`http://api:8000`). Local dev defaults to `http://127.0.0.1:8100`.
- The M0 page reports three states honestly: API reachable + DB ok, API
  reachable + DB degraded (HTTP 503), and API unreachable.
- Planned M1 screens: notebook list/create, notebook workspace (sources,
  grounded chat with citations), and an evidence panel showing cited chunks.
- Planned M2 screens: quiz flow, review session, progress/mastery view, agent
  activity trace and cost/latency.
- UI is deliberately plain in M0: one page, no external fonts, no UI framework.
  Visual polish is an M3 deliverable once the core loop exists.

## 6. Retrieval and generation (planned M1)

Starting configuration, to be measured against the golden set before tuning:

- **Chunking.** Structure-aware Markdown splitting with a target of roughly
  400–800 tokens and small overlap; headings kept as metadata and in text.
  Configurable size/overlap for experiment E1.
- **Embeddings.** Configurable OpenAI-compatible embedding model via the
  adapter; dimensions recorded; batch ingestion with retry; store vectors per
  chunk and model.
- **Hybrid retrieval.** Vector top-k by cosine distance and lexical top-k by
  full-text rank, combined with reciprocal rank fusion (`k = 60`). Default
  retrieval depth is a config value recorded in eval reports. Optional rerank
  only if experiment E3 shows a recall gain worth the latency/cost.
- **Grounded answer contract.** Evidence chunks are passed to the model as
  labelled, delimited blocks (`<source id="E1" ...>`). The model returns an
  answer with evidence IDs. The server maps IDs to stored chunk IDs, validates
  every citation, and rejects or retries any unknown citation. If retrieval
  evidence is insufficient, the model must return the refusal form, which is a
  first-class response and is counted in evaluations.
- **Refusal is a feature.** False confidence is worse than "not enough evidence
  in your sources". The refusal policy, prompt version, and retry budget are
  configurable and recorded per message.
- **Provider prompts** live in code with a `prompt_version` constant; changing
  them requires an eval rerun (see `docs/EVALUATION.md`).

## 7. Study agent (planned M2)

Full contract: `docs/AGENT.md`.

Summary: one bounded loop (`run_study_agent`) calling a model adapter with
typed tools over notebooks/sources/quizzes/cards/progress. The model proposes
tool calls; the server executes them, enforces budgets and invariants, records
every step and tool call, validates final citations, and returns a structured
`AgentResult`. State lives in Postgres; no in-memory conversation state beyond
a run. No orchestration framework.

## 8. Security, privacy, and trust boundaries

- **Secrets.** `.env` is gitignored; Compose passes keys only to `api`. Logs
  and traces redact keys. The browser receives only the validated answer,
  citations, and non-sensitive trace metadata. Health and errors never echo
  secrets.
- **Provider data flow.** Source excerpts and learner questions are sent to the
  configured provider to answer. This is stated in the README. Local embeddings
  are a future option; not required for v0.1.
- **Prompt injection.** Source text is untrusted. Prompts delimit and label
  evidence, instruct the model that evidence is data, and the tool layer never
  exposes environment variables, arbitrary files, or arbitrary URLs. Write
  tools are constrained to the current notebook's validated operations. The
  eval suite includes malicious documents and asserts injection success rate 0.
- **Web content (M1 URL ingestion).** Fetched URLs are limited to http/https,
  reject private/link-local/loopback targets (SSRF guard), cap redirects, body
  size, and content type.
- **Uploads (M1).** Size cap, type allowlist, no execution of document
  content; extracted text stored as data.
- **Spending.** Provider usage is recorded per call; M3 public demo adds rate
  limits and a hard spend cap. Locally, the key owner controls spend.
- **Auth.** None in M0–M2; service binds localhost. If port-forwarded or
  deployed, add auth before exposing content or keys.

## 9. Failure behaviour

| Failure | Behaviour |
| --- | --- |
| Database down | `/api/health` returns 503; web shows degraded state; readiness fails so Compose/orchestrator can restart. `/api/health/live` still 200 |
| Migration error | API container exits at start; no serving on half-migrated schema |
| Provider error/timeout | Bounded retries, then a clear error response; no partial answer marked grounded; trace records the failure |
| Invalid citation from model | Reject/retry within budget; if still invalid, return an error or refusal — never show unvalidated citations |
| Web cannot reach API | Page renders with "API unreachable" state, not a blank error |
| Low memory | Compose limits; no local models; builds run sequentially |

## 10. Deployment (M0)

- `compose.yaml` defines `db` (`pgvector/pgvector:pg17`), `api` (built from
  `./backend`), `web` (built from `./web`), with healthchecks and `depends_on`
  conditions. Host ports: `${WEB_PORT:-3100}`, `${API_PORT:-8100}`,
  `${POSTGRES_PORT:-5433}`, all bound to `127.0.0.1`.
- Compose interpolates defaults from `.env` or environment; the stack starts
  with no `.env` for local evaluation. `.env.example` documents variables.
- Data persists in the `pgdata` volume. `make down` stops; `make clean` (if
  added later) is the only destructive path and must remain explicit.
- Dev loop: `uv sync` in `backend/`, `pnpm install` in `web/`; run services
  locally or via Compose. Compose is the source of truth for ports and service
  DNS.

## 11. Decisions

**AD-001 — Single user, no auth before M3.** *Why:* the first job is to prove
the study loop and evals, not build accounts. *Consequence:* localhost binding
only; public demo requires auth, rate limits, and spend caps first. *Revisit:*
before any public URL or multi-user feature.

**AD-002 — Postgres + pgvector as the only stateful service.** *Why:* one
backup/operational surface fits the laptop and the project scope; exact cosine
scan is enough for a personal corpus. *Consequence:* no Redis, Elasticsearch,
or managed vector store in M1. *Revisit:* when measured latency or scale
exceeds the simple path; ANN index is part of that decision.

**AD-003 — Custom agent loop, no orchestration framework.** *Why:* the loop is
small, the security/budget/trace requirements are specific, and a framework
would hide the tool validation that is the portfolio point. *Consequence:*
`backend/app/agent/` owns the loop and tool registry; eval hooks use a fake
model adapter. *Revisit:* only with evidence that maintenance cost exceeds a
framework's.

**AD-004 — BYOK OpenAI-compatible provider boundary.** *Why:* one adapter
supports multiple providers/models and records model/version in traces and
evals; secrets stay server-side. *Consequence:* M1 starts with chat +
embeddings over an OpenAI-compatible endpoint; provider-specific features wait.
*Revisit:* if a required capability is provider-specific, extend the adapter,
not call sites.

**AD-005 — Next.js App Router + FastAPI split.** *Why:* typed UI with SSR and
clean separation from Python RAG/agent code; matches the target AI-engineering
skill set. *Consequence:* two runtimes in Compose; no shared TypeScript/Python
types yet (API schemas are the contract).

**AD-006 — Plain SQL migrations with a small runner.** *Why:* readable
schema, no ORM/migration framework lock-in, idempotent in container start.
*Consequence:* schema changes are append-only SQL + docs update; repository
code uses parameterized SQL (psycopg), no query builder.

**AD-007 — No worker service in M0.** *Why:* no async work exists yet, and an
idle stub is wasted memory. *Consequence:* M1 ingestion is synchronous until
measured blocking justifies a worker and queue/claim design.

**AD-008 — Learner owns review ratings and attempts.** *Why:* active recall
only works if the model's sense of mastery comes from real evidence. The agent
schedules and coaches but cannot fabricate ratings or attempts. *Consequence:*
FSRS state updates happen from UI/API review submissions; agent tools can
create cards/quizzes and recommend sessions, but `update_mastery` requires
recorded attempt evidence.

## 12. Open questions and revisit triggers

- **ANN index:** add only after measuring exact-scan latency on a realistic
  corpus; record before/after in the eval report.
- **Worker:** add when ingestion request time or concurrency measurably harms
  the UI; likely around large PDFs or batches.
- **Reranking:** only if E3 shows a meaningful Recall@5/MRR gain.
- **Embedding locality:** local embedding option remains possible for privacy
  or offline use, but is out of scope until the API path is evaluated.
- **Structured output transport:** provider JSON-mode vs tool-call schema for
  the grounded answer contract; decide in M1 with the eval harness and record
  the chosen format.
- **Streaming:** start non-streaming for simplicity and traceability; add SSE
  only if latency feels bad with measured end-to-end timings.
