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

### 3.2 M1 tables (implemented in `0002_retrieval_chat.sql`)

- `conversations` — `id uuid pk`, `notebook_id uuid not null` → notebooks
  cascade, `title text not null`, `created_at`, `updated_at`; index on
  `(notebook_id, updated_at desc)`.
- `messages` — `id uuid pk`, `conversation_id uuid not null` → conversations
  cascade, `role text check in ('user','assistant')`, `content text not null`,
  `citations jsonb not null default '[]'`, `insufficient_evidence boolean not
  null default false`, `model text`, `prompt_version text`, `latency_ms
  integer`, `usage jsonb`, `created_at`; index `(conversation_id, created_at)`.
  `0004_message_sequence.sql` adds a monotonic `sequence` so message order is
  stable within a conversation even when timestamps tie.
- `retrieval_runs` — `id uuid pk`, `conversation_id uuid` → cascade,
  `message_id uuid` → set null, `notebook_id uuid` → cascade, `query text`,
  `config jsonb` (retrieval config + embedding model/dimensions + prompt
  version), `retrieved jsonb` (chunk IDs, evidence IDs, ranks, scores),
  `latency_ms integer`, `created_at`; indexes on conversation and message.
- `0003_optional_source_origin.sql` makes `sources.origin` nullable for pasted
  notes (URL sources still record the final URL as origin).

`chunk_embeddings.embedding` is deliberately an untyped `vector`: dimensions are
recorded per model, and retrieval filters `model` + `dimensions` and adds
`CAST(... AS vector(dim))` with a validated integer. This avoids tying the
schema to one provider's dimension.

M2 tables remain planned: `quizzes`, `quiz_questions`, `quiz_options`,
`attempts`, `concepts`, `concept_mastery`, `flashcards`, `reviews` (FSRS state
and rating history), `notes`, `agent_runs`, `agent_steps`, `tool_calls`.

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
    config.py       pydantic-settings; .env in repo root when present, env wins;
                    database_url, provider settings (SecretStr keys), retrieval
                    defaults, provider_mode, request_limits
    constants.py    REFUSAL_MESSAGE
    errors.py       ServiceError + NotFound/Input/PayloadTooLarge/NoSources/
                    ProviderFailure/GroundedAnswerError → status mapping
    db.py           Database(psycopg AsyncConnectionPool); open/close/ping,
                    row-dict connections, transaction helper
    main.py         create_app(settings=None); lifespan builds provider + db;
                    routers; ServiceError → {"detail": ...}
    migrate.py      migration runner (python -m app.migrate)
    providers/      base.py (ChatMessage/ChatResult/EmbeddingResult,
                    ProviderError, Provider protocol), demo.py (keyless
                    deterministic provider), openai_compatible.py (HTTP adapter,
                    retries, batching, usage), factory.py (auto|demo|openai)
    rag/            text.py (normalize, HTML extraction), chunking.py
                    (markdown-char-v1), fetch.py (URL validation/SSRF + size
                    caps + redirects), prompt.py (m1-grounded-v1 + evidence
                    blocks + canary), citations.py (parse + server validation),
                    retrieval.py (vector + lexical SQL, RRF)
    api/            health.py, meta.py, notebooks.py, sources.py, chat.py,
                    conversations.py, deps.py, schemas.py
    services/       notebooks.py, ingest.py, chat.py, conversations.py,
                    serializers.py
    agent/          reserved: M2 study harness (docs/AGENT.md)
  migrations/       0001 init, 0002 retrieval/chat, 0003 origin nullable,
                    0004 message_sequence
  tests/            offline unit tests; integration tests gated by env var
```

The dependency direction is one-way: routes → services → `rag/` + `providers/`
+ `db.py`. `providers/` is the only place that calls an LLM/embedding HTTP
endpoint; no vendor-specific calls appear elsewhere.

Health contract (implemented):

- `GET /api/health/live` → `200 {"status": "ok"}` — process is alive; does not
  touch the database.
- `GET /api/health` → `200 {"status": "ok", "version": "0.2.0", "checks": {"database": "ok"}}`
  when the database answers `SELECT 1`; `503 {"status": "degraded", "version": "0.2.0", "checks": {"database": "error"}}`
  when it does not. The readiness endpoint never leaks the database URL or
  credentials.

Error handling: status codes are meaningful (404 missing resource, 413 payload
too large, 422 validation/no evidence, 502 provider or grounded-answer failure,
503 dependency unavailable). Provider failures fail closed; no answer is
returned as grounded if validation did not complete. Details stay in server
logs and traces; responses carry a short `detail` message and never keys.

## 5. Frontend structure

```
web/
  app/layout.tsx              metadata, viewport (theme-color, color-scheme),
                              skip link, shell
  app/page.tsx                M1 notebook library + create form (server)
  app/actions.ts              server actions (create notebook, add source, ask)
  app/notebooks/[id]/page.tsx workspace (sources + chat, SSR initial data)
  app/notebooks/[id]/not-found.tsx
  app/globals.css             Seal & Paper tokens + layout
  components/                 masthead, notebook-list, create-notebook-form,
                              source-form, source-list, chat-panel,
                              answer-content, api-error-panel, stamps, icons
  lib/                        api client (server-only), types, formatting
  next.config.ts              output: "standalone"
```

- Server components fetch the API; `API_URL` is a runtime env var in Compose
  (`http://api:8000`). Local dev defaults to `http://127.0.0.1:8100`.
- M1 screens: notebook library/create; notebook workspace with source list,
  add-source form (Markdown/text/URL, optional client-side file load), and
  grounded chat with citation cards and an `INSUFFICIENT EVIDENCE` state.
- Mutations go through server actions; provider keys never reach the browser.
  Errors render an `ApiErrorPanel` with the server's safe `detail` message.
- The chat thread is client component state for M1: the API persists
  conversations/messages/retrieval traces and serves
  `GET /api/conversations/{id}`, but reloading the workspace starts a fresh
  visible thread. Thread restoration is an M2 UI item.
- M2 screens (planned): quiz flow, review session, progress/mastery view, agent
  activity trace and cost/latency.
- Visual system: `docs/DESIGN.md` (Seal & Paper; Wada Sanzo palette; flat
  sheets, stamps, no shadows/gradients/webfonts).

## 6. Retrieval and generation (implemented M1)

Implemented defaults, measured against the golden set in `evals/reports/`:

- **Chunking (`markdown-char-v1`).** Markdown split by headings (levels 1–4
  outside fenced code); each section is windowed at `MAX_CHUNK_CHARS = 3000`
  characters with `OVERLAP_CHARS = 200`; heading path becomes `heading`
  metadata and is prepended to chunk text. Character-based, not token-based:
  deterministic and dependency-free for M1, with token-accurate sizing left to
  experiment E1. `CHUNKER_VERSION` is recorded in source metadata and reports.
- **Embeddings.** Provider adapter embeds in batches (64 for the
  OpenAI-compatible adapter) with retry and timeout; `model` + `dimensions` are
  stored per chunk; query embedding uses the same model/dimensions recorded in
  retrieval config. Text sources cap at 1,000,000 characters; URL fetches cap
  at 1,000,000 bytes and 3 redirects with SSRF validation.
- **Hybrid retrieval.** Vector top-k by cosine over exact scan
  (`vector_k = 10`), lexical top-k by Postgres full-text over
  `to_tsvector('simple', chunk_text)` (`lexical_k = 10`), fused with reciprocal
  rank fusion (`rrf_k = 60`; score `1/(k + rank)`, deduped per leg, deterministic
  tie-break by chunk ID). `evidence_k = 6` labels the prompt blocks
  `E1..E6`; eval retrieval metrics request `evidence_k = max(10, evidence_k)`
  for Recall@10. All values are recorded per run. ANN index is not added:
  exact scan is measured and adequate on the corpus.
- **Grounded answer contract (`m1-grounded-v1`).** Evidence blocks are
  labelled, HTML-escaped `<source id="E1" title="..." heading="...">` blocks;
  the system prompt declares evidence untrusted data, requires JSON
  `{"answer": "... [E#]", "insufficient_evidence": bool}`, and includes a
  prompt-version canary for leak detection. The provider is called
  non-streaming, temperature 0, with JSON-object response mode in the
  OpenAI-compatible adapter.
- **Validation & retry.** `parse_model_output` accepts raw or fenced JSON with
  exactly the two contract fields; `validate_citations` maps `[E#]` markers to
  the retrieved stored chunk IDs and rejects unknown markers/empty answers. Up
  to 2 attempts; on failure the API returns 502 and never persists a grounded
  answer. Refusal (`insufficient_evidence: true`) returns the canonical
  `REFUSAL_MESSAGE`, no citations, and is persisted/traced.
- **Persistence.** In one transaction: conversation (title = first 80 chars of
  the question when new), user message, assistant message (model,
  prompt_version, latency, usage), retrieval run (query, config, retrieved
  chunks with evidence IDs/ranks/scores). Citation payloads carry
  `evidence_id`, `chunk_id`, `source_id`, `source_title`, `heading`, `ordinal`,
  and a 240-char snippet.
- **Keyless demo provider.** Default when no provider env vars are set:
  `demo-extractive-v1` answers by extracting overlapping text from evidence
  blocks; `demo-hash-v1` embeds hashed lexical n-grams (384 dims). It exists for
  offline tests, reproducible baselines, and a zero-cost first run; it is not a
  quality model and is always labelled `Demo Provider` in the UI.
- **BYOK adapter.** `providers/openai_compatible.py` calls any OpenAI-compatible
  `/chat/completions` and `/embeddings`; keys are `SecretStr`, redacted from
  errors; 2 retries on 429/5xx/timeouts; usage parsed. Unit-tested with a
  scripted HTTP stub; not yet run against a live endpoint in this environment.
- **Refusal is a feature.** False confidence is worse than "not enough evidence
  in your sources". The refusal policy, prompt version, and retry budget are
  recorded per message.
- **Provider prompts** live in `backend/app/rag/prompt.py` with
  `PROMPT_VERSION = "m1-grounded-v1"`; changing them requires an eval rerun
  (see `docs/EVALUATION.md`).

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
| Database down | `/api/health` returns 503; web workspace shows an API error panel; readiness fails so Compose/orchestrator can restart. `/api/health/live` still 200 |
| Migration error | API container exits at start; no serving on half-migrated schema |
| Provider error/timeout | Bounded retries in adapter, then HTTP 502 `ProviderFailure`; no message/retrieval trace persisted for the failed turn; server logs the cause without keys |
| Invalid citation from model | Reject/retry (max 2 attempts); if still invalid, HTTP 502 `GroundedAnswerError` — never show or persist unvalidated citations |
| Provider returns refusal | Persisted as a normal assistant message with `insufficient_evidence = true`, canonical refusal text, empty citations |
| Web cannot reach API | Library/workspace render `ApiErrorPanel` with a safe message; no blank error page |
| URL is private/invalid or fetch fails | 422 for blocked/invalid URL before insert; source row marked `failed` with a safe error message for fetch failures (201 response) |
| Source has no text/chunks | 422 `InputError` (empty) or 400 `NoSourcesError`/422 no ready evidence on chat |
| Low memory | Compose limits; no local models; builds run sequentially |

## 10. Deployment (M0/M1)

- `compose.yaml` defines `db` (`pgvector/pgvector:pg17`), `api` (built from
  `./backend`), `web` (built from `./web`), with healthchecks and `depends_on`
  conditions. Host ports: `${WEB_PORT:-3100}`, `${API_PORT:-8100}`,
  `${POSTGRES_PORT:-5433}`, all bound to `127.0.0.1`. Each service has a
  512 MiB memory limit.
- Compose interpolates defaults from `.env` or environment; the stack starts
  with no `.env` for local evaluation using the demo provider. `.env.example`
  documents database, port, and BYOK provider variables; empty provider values
  are ignored (`env_ignore_empty`) so a copied example still selects demo mode.
- `api` runs `python -m app.migrate` at container start, then uvicorn on port
  8000. `web` runs Next standalone on 3000 with `API_URL=http://api:8000`.
- Images: `api` uses `python:3.12-slim` with `uv` (frozen lock, no dev deps,
  non-root `studyloop` user); `web` uses `node:22-alpine` multi-stage build
  (frozen lockfile, standalone runner, non-root user). `backend/.dockerignore`
  and `web/.dockerignore` keep `.venv`/`node_modules`/caches out of contexts.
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

**AD-009 — Deterministic demo provider is the keyless default.** *Why:* the
machine had no provider key, tests and baselines must run offline, and a
deterministic provider validates the full plumbing (retrieval, prompt,
citation/refusal/schema/injection gates) at zero cost. *Consequence:* default
stack and committed baselines are demo-provider runs; UI and reports label the
provider; live BYOK baseline is an explicit remaining gate. *Revisit:* replace
the default once a live key is available in the environment; keep the demo
provider for tests/CI.

**AD-010 — Exact cosine scan + RRF; no ANN index yet.** *Why:* corpus is small
(69 chunks across 8 documents; 60-question eval) and exact scan is predictable;
pgvector ANN tuning would add a variable before the evaluation loop is stable.
*Consequence:* retrieval SQL scores all ready chunks for a notebook/model;
`vector_k`, `lexical_k`, `rrf_k`, `evidence_k` are recorded in retrieval config.
*Revisit:* when corpus size or measured p95 retrieval latency hurts.

**AD-011 — JSON-in-text answer contract with server validation.** *Why:* the
evidence-ID mapping and refusal shape need strict server control; requiring
JSON `{answer, insufficient_evidence}` with `[E#]` markers works across
OpenAI-compatible providers without provider-specific tool schemas, and is
deterministic to validate. *Consequence:* parser accepts fenced JSON, validates
all markers against retrieved chunk IDs, retries once, errors closed; prompt
version `m1-grounded-v1` includes a leak canary. *Revisit:* if provider
structured-output modes prove more reliable in live evals.

**AD-012 — Synchronous ingestion; no worker.** *Why:* the corpus is small and
source counts are low; a queue would be an idle stub in Compose. *Consequence:*
ingestion runs inside the API request with a 1 MB text/URL cap; failures mark
the source `failed` with a safe message. *Revisit:* when measured request
latency or large PDFs justify a worker.

**AD-013 — URL ingestion is guarded synchronously, with SSRF checks.**
*Why:* URL sources are part of M1 and untrusted input; the app runs on a
personal network, so blocking loopback/private/link-local targets and capping
redirects/size/content type is the minimum responsible path. *Consequence:*
`validate_public_url` resolves DNS and rejects non-global addresses; fetches
are bounded (3 redirects, 1 MB, 10 s). *Revisit:* if a worker/proxy fetch
isolation is added.

**AD-014 — Conversation thread is client state in M1.** *Why:* the M1 browser
flow needs a working cited chat, while the persistence/API contract is already
the portfolio point; restoring thread history adds cookie/conversation selection
that is not needed to verify grounded answers. *Consequence:* reload starts a
fresh visible thread; API history is complete via
`GET /api/conversations/{id}`. *Revisit:* in M2 UI with explicit conversation
selection and a cookie or query param.

## 12. Open questions and revisit triggers

- **ANN index:** add only after measuring exact-scan latency on a realistic
  corpus; record before/after in the eval report.
- **Worker:** add when ingestion request time or concurrency measurably harms
  the UI; likely around large PDFs or batches.
- **Reranking:** only if E3 shows a meaningful Recall@5/MRR gain.
- **Embedding locality:** local embedding option remains possible for privacy
  or offline use, but is out of scope until the API path is evaluated.
- **Live-provider baseline:** run `demo` → live OpenAI-compatible configs on
  dev and full sets; compare retrieval/citation/refusal/latency/cost; add human
  citation audit. *Trigger:* provider key available in `.env`.
- **Demo-provider false refusal:** 0.40 on answerable questions; improve
  extractive answer composition or label clearly; this is a demo limitation,
  not a retrieval-quality claim.
- **Structured output transport:** decided as JSON-in-text with strict parsing
  (AD-011); revisit if live provider evals show malformed-output problems.
- **Streaming:** start non-streaming for simplicity and traceability; add SSE
  only if latency feels bad with measured end-to-end timings.
