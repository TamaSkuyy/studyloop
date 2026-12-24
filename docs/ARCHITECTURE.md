# Architecture

Status: **M0, M1, M2, and M3 are implemented** (M2 study loop and study agent
implemented 2026-12-22; M3 access-code demo hardening, limits, observability,
seeded demo, and ablations implemented 2026-12-23). The default stack runs the
keyless deterministic demo provider; live BYOK baselines for M1–M3 and a hosted
public URL remain open as recorded in `ROADMAP.md` and `README.md`.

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
- **Local-first single-user.** Host ports bind `127.0.0.1` by default. M3 adds
  one shared access code for the local/shareable demo, not accounts, roles, or
  multi-tenancy; see `docs/DEMO.md` for the operator recipe before exposing a
  public URL.

## 2. System overview

```
 Browser (single user)
     │  HTTP, localhost
     ▼
 ┌─────────────────────────────┐     ┌──────────────────────────────┐
 │ web  (Next.js, :3000→3100)  │────▶│ api  (FastAPI, :8000→8100)   │
 │ SSR UI, server actions      │     │ health, ingest, retrieval,   │
 └─────────────────────────────┘     │ chat, study loop, agent      │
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
  default; mutations go through server actions. It fetches the API server-side
  (`API_URL`, default `http://127.0.0.1:8100`). Browser code never receives
  provider credentials.
- **api** — FastAPI on Python 3.12. Runs migrations at container start and owns
  all provider calls, validation, study state, the bounded agent loop, and
  state transitions.
- **db** — Postgres 17 with pgvector. One datastore for relational state,
  vectors, and full-text search. No separate vector database.
- **worker** — *not present*. Ingestion, generation, and agent runs stay
  synchronous while documents are small. Add a worker only when a measured
  request path blocks too long.
- **provider adapter** — implemented. One module owns chat-completion,
  embeddings, and M2 tool-calling turns, plus timeouts, retries, and usage
  accounting.

Request paths:

1. **M0 health.** Browser → web SSR `GET /` → server-side `GET {API_URL}/api/health`
   → API pings Postgres. Web renders API/DB status; an API or DB outage still
   renders the page with a degraded state.
2. **M1 grounded chat (implemented).** Browser → `POST /api/notebooks/{id}/chat`
   → retrieve chunks (vector + lexical) → prompt with delimited evidence →
   provider → server validates citations → persist message + cited chunk IDs →
   response.
3. **M2 study loop (implemented).** Browser → `POST /api/notebooks/{id}/quizzes`,
   `/flashcards`, `/quizzes/{quiz_id}/grade`, `/flashcards/{id}/review`, or
   `/notes` → retrieve selected evidence → provider JSON generation/grading
   (server-validated, one retry) → persist quiz/cards/attempt/review in one
   transaction → progress and FSRS due queue reflect recorded attempts and
   learner ratings only.
4. **M2 study agent (implemented).** Browser → `POST /api/notebooks/{id}/agent/chat`
   → bounded tool loop (`docs/AGENT.md`) → tool registry over sources, study
   state, generation, grading, and notes → server validates citations and tool
   invariants → persist run, steps, tool calls, messages → response + trace
   endpoints.
5. **M3 demo surface (implemented).** Every `/api/*` request passes one outer
   middleware: request id + structured `http_request` log, per-IP sliding
   windows (general/heavy/login), bearer auth when `AUTH_ENABLED=true` (public:
   health, meta, auth endpoints), daily UTC caps checked against the
   `provider_calls` ledger (fail-closed `503`), error rendering as JSON, and
   one best-effort `request_events` row. Provider calls run through a metering
   wrapper that records `provider_calls`; `GET /api/observability/summary`
   aggregates both tables for the `/observability` page. The web app keeps the
   signed session token in an HttpOnly `SameSite=Lax` cookie and sends it to
   the API as an `Authorization: Bearer` header from server code; `web/proxy.ts`
   redirects signed-out page requests to `/login`.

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

### 3.3 M2 tables (implemented in `0005_study_loop.sql`)

| Table | Columns | Notes |
| --- | --- | --- |
| `concepts` | `id uuid PK`, `notebook_id uuid FK→notebooks CASCADE`, `name text`, `created_at`; unique `(notebook_id, name)` | One row per study concept label generated with quizzes/cards. |
| `concept_mastery` | `concept_id uuid PK FK→concepts CASCADE`, `notebook_id uuid FK→notebooks CASCADE`, `mastery float 0..1`, `attempt_count int`, `correct_count int`, `last_attempt_at`, `updated_at` | Derived only from recorded `attempts`; no direct mastery write path. |
| `quizzes` | `id uuid PK`, `notebook_id uuid FK→notebooks CASCADE`, `title text`, `difficulty text check easy\|medium\|hard`, `source_ids jsonb`, `concept_ids jsonb`, `prompt_version text`, `provider text`, `model text`, `usage jsonb`, `rejected_count int`, `created_at` | Generation run metadata; evidence is stored per question. |
| `quiz_questions` | `id uuid PK`, `quiz_id uuid FK→quizzes CASCADE`, `notebook_id uuid FK→notebooks CASCADE`, `concept_id uuid FK→concepts SET NULL`, `ordinal int`, `kind text check mcq\|short`, `prompt text`, `options jsonb` (`[{key,text}]` for MCQ), `correct_option int`, `reference_answer text`, `explanation text`, `evidence_chunk_ids jsonb`, `created_at`; unique `(quiz_id, ordinal)` | CHECK enforces MCQ has `correct_option`, short has `reference_answer`. Every row has validated evidence chunk IDs. |
| `attempts` | `id uuid PK`, `notebook_id uuid`, `question_id uuid FK→quiz_questions CASCADE`, `concept_id uuid FK→concepts SET NULL`, `user_answer text`, `correct bool`, `score float 0..1`, `feedback text`, `evidence_chunk_ids jsonb`, `graded_by text check mcq\|exact\|rubric\|model`, `source text check learner\|agent`, `conversation_id uuid FK→conversations SET NULL`, `model text`, `usage jsonb`, `created_at` | Immutable grade evidence; the only input to mastery updates. |
| `flashcards` | `id uuid PK`, `notebook_id uuid FK→notebooks CASCADE`, `concept_id uuid FK→concepts SET NULL`, `front text`, `back text`, `evidence_chunk_ids jsonb`, `prompt_version text`, `provider text`, `model text`, `fsrs_state smallint 1..3`, `fsrs_step int`, `stability float`, `difficulty float`, `due_at timestamptz`, `last_review_at`, `reps int`, `lapses int`, `created_at` | FSRS state; `state` 1=Learning, 2=Review, 3=Relearning. Initial state is new/due now. |
| `reviews` | `id uuid PK`, `flashcard_id uuid FK→flashcards CASCADE`, `notebook_id uuid`, `rating smallint 1..4`, `state_before jsonb`, `state_after jsonb`, `interval_days float`, `reviewed_at`, `created_at` | Learner-only rating history (`1 again, 2 hard, 3 good, 4 easy`); written only by the review endpoint. |
| `notes` | `id uuid PK`, `notebook_id uuid FK→notebooks CASCADE`, `content text`, `evidence_chunk_ids jsonb`, `created_by text check agent\|learner`, `run_id uuid FK→agent_runs SET NULL`, `created_at` | Agent `write_note` or learner note; content is redacted before storage; evidence is notebook-scoped. |
| `agent_runs` | `id uuid PK`, `notebook_id uuid FK→notebooks CASCADE`, `conversation_id uuid FK→conversations CASCADE`, `status text check running\|completed\|refused\|budget_exceeded\|invalid_output\|error`, `result_kind text check grounded_answer\|study_action\|study_status\|insufficient_evidence`, `model text`, `prompt_version text`, `started_at`, `finished_at`, `step_count int`, `tool_call_count int`, `input_tokens int`, `output_tokens int`, `latency_ms int`, `error_code text`, `error_message text`, `created_at` | One row per study-agent run; budgets and outcome recorded here. |
| `tool_calls` | `id uuid PK`, `run_id uuid FK→agent_runs CASCADE`, `step_index int`, `tool_name text`, `arguments jsonb`, `status text check ok\|error`, `result_summary jsonb`, `error_code text`, `side_effect jsonb`, `latency_ms int`, `created_at` | Redacted arguments and bounded result summary; full source text is never copied into traces. |
| `agent_steps` | `id uuid PK`, `run_id uuid FK→agent_runs CASCADE`, `step_index int`, `kind text check model\|tool\|validation\|final`, `tool_call_id uuid FK→tool_calls SET NULL`, `latency_ms int`, `input_tokens int`, `output_tokens int`, `payload jsonb`, `created_at` | Ordered trace of model turns, tool calls, validation attempts, and the final outcome. |

`messages` (`0005`) gains `agent_run_id uuid FK→agent_runs SET NULL` and
`kind text check grounded_answer|study_action|study_status|insufficient_evidence`
so agent turns are distinguishable from M1 chat turns in the same conversation.
`0005` also adds `attempts`, `reviews`, notes, and trace indexes.

### 3.4 M3 tables (implemented in `0006_m3_observability.sql`)

- `request_events` — one row per non-health `/api/*` request: `request_id`,
  `method`, `path`, `route` (matched route template or normalized path),
  `status`, `latency_ms`, `error_code` / `error_message` (sanitized, 5xx only
  in summaries), `client_ip` (first trusted `X-Forwarded-For` hop or socket
  peer, clipped), `created_at`. No request bodies, query values, tokens, or
  access codes are stored.
- `provider_calls` — the provider-call ledger and daily cap source: `request_id`,
  `endpoint`, optional `notebook_id` (`SET NULL` on notebook delete), `provider`,
  `method` (`chat|embed|complete`), `model`, token counts (`input_tokens`,
  `output_tokens`, `total_tokens`), `cost_usd` (nullable unless prices are
  configured), `latency_ms`, `status` (`ok|error`), `error_code`, `created_at`.
  Rows are indexed by `created_at` and `notebook_id`.
- No automatic retention job is added; rows accumulate in Postgres and can be
  truncated by the operator (see `docs/DEMO.md` §3). Daily request/token/USD
  caps are computed from `provider_calls` for the current UTC day; there is no
  separate ledger table.

### 3.5 Migration policy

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
                    defaults, provider_mode, request_limits, M2 agent budgets,
                    study limits, optional price-per-1M-tokens, redaction terms,
                    M3 auth/session/cookie/proxy, rate limits, daily caps, spend
                    cap, observability/log settings
    constants.py    REFUSAL_MESSAGE, M2 limits, prompt versions, agent budgets
    errors.py       ServiceError + NotFound/Input/PayloadTooLarge/NoSources/
                    Conflict/NotReady/ProviderFailure/GroundedAnswerError/
                    AuthenticationError/RateLimitError/BadRequestError/
                    UsageLedgerError → status mapping (optional headers, e.g.
                    Retry-After)
    db.py           Database(psycopg AsyncConnectionPool); open/close/ping,
                    row-dict connections, transaction helper
    main.py         create_app(settings=None); lifespan builds metered provider
                    + db; routers; M3 middleware; ServiceError → {"detail": ...}
    migrate.py      migration runner (python -m app.migrate)
    security/       tokens.py (access-code verification, HMAC bearer issue/verify,
                    subject + TTL), rate_limit.py (in-process sliding window
                    limiter), middleware.py (outer ASGI middleware: context,
                    limits, auth, daily caps, JSON errors, request logging +
                    request_events)
    observability/  context.py (request/provider request-scoped context),
                    redaction.py (secret/pattern sanitization),
                    logging.py (JSON http_request/app_error lines),
                    events.py (best-effort request_events/provider_calls writes),
                    metering.py (metered Provider wrapper),
                    limits.py (daily request/token/USD checks against the ledger,
                    fail-closed), summary.py (windowed dashboard payload)
    seed.py         deterministic demo seed (python -m app.seed [--reset]);
                    idempotent, never invents learner ratings
    demo_corpus/    original Markdown notes seeded into the demo notebook
    providers/      base.py (ChatMessage/ChatResult/EmbeddingResult,
                    AgentTool/AgentToolCall/ModelTurn, ProviderError, Provider
                    protocol incl. complete()), demo.py (keyless deterministic
                    provider: extractive chat, M2 generation/grading JSON, tool
                    agent policy), openai_compatible.py (HTTP adapter, tools,
                    retries, batching, usage), factory.py (auto|demo|openai)
    rag/            text.py (normalize, HTML extraction), chunking.py
                    (markdown-char-v1), fetch.py (URL validation/SSRF + size
                    caps + redirects), prompt.py (m1-grounded-v1 + evidence
                    blocks + canary), citations.py (parse + server validation),
                    retrieval.py (vector + lexical SQL, RRF), study_prompts.py
                    (m2-quiz-v1, m2-flashcards-v1, m2-grade-v1)
    api/            health.py, meta.py, notebooks.py, sources.py, chat.py,
                    conversations.py, study.py, agent.py, auth.py,
                    observability.py, deps.py, schemas.py
    services/       notebooks.py, ingest.py, chat.py, conversations.py,
                    study.py (quiz/card/note/progress/source queries),
                    generation.py (grounded quiz + card JSON generation),
                    grading.py (MCQ/exact/model short-answer grading + mastery),
                    fsrs.py (FSRS card state + deterministic scheduler wrapper),
                    serializers.py
    agent/          implemented M2 study harness (docs/AGENT.md): contracts,
                    prompts, citations, trace, registry, runner, tools/
                    {sources,study,generate,grade,notes}.py
  migrations/       0001 init, 0002 retrieval/chat, 0003 origin nullable,
                    0004 message_sequence, 0005 study_loop, 0006 m3_observability
  tests/            offline unit tests + M3 auth/limits/observability tests;
                    integration tests gated by STUDYLOOP_TEST_DATABASE_URL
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

Error handling: status codes are meaningful (400 bad request, 401 missing or
invalid session + `WWW-Authenticate: Bearer`, 404 missing resource, 409 state
conflict, 413 payload too large, 422 validation/no evidence, 429 rate limit or
daily cap with `Retry-After`, 502 provider or grounded-answer failure, 503
dependency unavailable or unreadable usage ledger). Provider failures fail
closed; no answer is returned as grounded if validation did not complete.
Details stay in server logs and traces; responses carry a short `detail`
message and never keys, tokens, or access codes; unhandled 500s return
`{"detail": "Internal server error."}` and emit an `app_error` log line.

## 5. Frontend structure

```
web/
  app/layout.tsx              metadata, viewport (theme-color, color-scheme),
                              skip link, shell
  app/page.tsx                notebook library + create form (server)
  app/actions.ts              server actions (create notebook, add source, ask)
  app/auth-actions.ts         M3 server actions (sign in / sign out); set and
                              clear the HttpOnly session cookie
  app/study-actions.ts        M2 server actions (quiz, grade, cards, review,
                              note, agent chat)
  app/login/page.tsx          M3 access-code sign-in page
  app/observability/page.tsx  M3 observability dashboard (SSR summary; 24h /
                              3d / 7d window links)
  app/notebooks/[id]/page.tsx workspace shell + tab navigation (SSR initial
                              data; Library / Quizzes / Review / Progress /
                              Assistant tabs)
  app/notebooks/[id]/not-found.tsx
  app/error.tsx, global-error.tsx, loading.tsx, not-found.tsx
  app/healthz/route.ts        container healthcheck (`ok`, no API call, not
                              guarded by `proxy.ts`)
  app/globals.css             Seal & Paper tokens + full-bleed layout +
                              M2/M3 sections
  components/                 masthead, site-footer, stamp, notebook-list,
                              create-notebook-form, login-form, source-form,
                              source-list, chat-panel, answer-content,
                              api-error-panel, form-message, not-found-panel,
                              icons, study-tabs, quiz-generate-form,
                              quizzes-view, quiz-runner,
                              flashcard-generate-form, review-view,
                              review-session, progress-view, notes-list,
                              assistant-view, agent-chat, run-trace,
                              observability-view
  lib/                        api + study-api clients (server-only, attach the
                              bearer token from the cookie), auth.ts,
                              auth-shared.ts, session-cookie.ts, types,
                              formatting
  proxy.ts                    M3 pre-render route guard (Next.js 16 proxy)
  next.config.ts              output: "standalone", security headers
```

- Server components fetch the API; `API_URL` is a runtime env var in Compose
  (`http://api:8000`). Local dev defaults to `http://127.0.0.1:8100`.
- The page shell is full-bleed (`width: 100%`, fluid gutters, `min-height:
  100dvh`) rather than a fixed centered column. UI labels are product-facing
  only: there are no milestone stamps and the keyless provider reads as a
  neutral `Local provider` stamp, with the technical provider name (`demo`)
  reserved for API metadata, traces, and docs.
- The web container healthcheck probes `GET /healthz`, a minimal
  `force-dynamic` route returning `ok` with `Cache-Control: no-store`; it makes
  no API call and is outside the `proxy.ts` matcher. Do not point the probe at
  `/`: `/` redirects to `/login`, whose server render calls
  `/api/auth/session`, so a 5-second probe would add ~36 auth requests/min to
  `request_events` and the general rate-limit bucket.
- Library tab (M1): notebook library/create; notebook workspace with source
  list, add-source form (Markdown/text/URL, optional client-side file load),
  and grounded chat with citation cards and an `INSUFFICIENT EVIDENCE` state.
- Mutations go through server actions; provider keys never reach the browser.
  Errors render an `ApiErrorPanel` with the server's safe `detail` message.
- The M1 Ask thread is client component state: the API persists
  conversations/messages/retrieval traces and serves
  `GET /api/conversations/{id}`, but reloading the workspace starts a fresh
  visible thread.
- M3 access gate (implemented): `web/proxy.ts` performs a pre-render session
  check for `/`, `/notebooks/*`, and `/observability`: signed out with auth
  enabled → HTTP 307 `/login?next=<path>`; `/login` while signed in → safe
  `next`; auth disabled → `/login` redirects to `/`. The guard fails open on
  API/network errors so pages can render their own error panel instead of a
  redirect loop, and never logs the token. `requireSession` in pages remains
  the source of truth and still redirects whenever the guard lets a request
  through. The sign-in server action (`auth-actions.ts`) posts the access code
  to `POST /api/auth/login` and stores the returned token in an HttpOnly
  `studyloop_session` cookie (`Secure` when `COOKIE_SECURE=true`, `SameSite=Lax`);
  `lib/api.ts` attaches it as `Authorization: Bearer` on server-side fetches.
  The access code itself is never persisted client-side or logged. Sign-out
  calls `POST /api/auth/logout` and clears the cookie.
- M3 screens (implemented): **Sign in** (`/login`: access code form, safe error
  panel, rate-limit copy, no code echo) and **Observability**
  (`/observability`: today-against-limits, request/retrieval/provider/agent
  stats, recent errors/runs/retrievals, reporting boundaries; links switch the
  24h/3d/7d window). Observability is visible to every signed-in session.
- Security headers in `next.config.ts`: `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`,
  `Cross-Origin-Opener-Policy`, `X-DNS-Prefetch-Control`, `poweredByHeader:
  false`. Deliberately no CSP/HSTS (inline App Router bootstrap needs nonces;
  local stack is plain HTTP) — see `docs/DESIGN.md` M3 limitations.
- M2 screens (implemented): **Quizzes** (generate form, quiz list, quiz runner
  with per-question submit → score/feedback/explanation/mastery delta/evidence
  refs, summary), **Review** (flashcard generation, due queue, front → reveal →
  Again/Hard/Good/Easy rating, interval feedback), **Progress** (due/total
  cards, quizzes, attempts, accuracy, concept mastery meters, recent attempts,
  notes with citations), and **Assistant** (agent chat, suggested prompts,
  citation cards resolved from inline `[chunk_id]`, status badges, run trace
  disclosure with steps/tool calls/tokens/latency/cost-or-unavailable, server-
  backed run history). The assistant visible thread is client state too; run
  history and traces reload from the API.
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

### 6.1 Study loop (implemented M2)

All routes live under `/api/notebooks/{notebook_id}` (`backend/app/api/study.py`)
and return the v2 study contract:

- `POST/GET /quizzes`, `GET /quizzes/{quiz_id}`,
  `POST /quizzes/{quiz_id}/grade` — quiz generation, read, and per-question
  grading. Quiz detail never reveals answers before grading.
- `POST/GET /flashcards` (`?due=true` for the due queue),
  `POST /flashcards/{flashcard_id}/review` — card generation, deck, and
  learner-rated FSRS review.
- `GET /progress` — due/total cards, quiz/attempt counts, accuracy (`null`
  until an attempt exists), concepts with mastery and counts, recent attempts.
- `GET/POST /notes` — redacted notes with resolved notebook-scoped citations.
- `GET /sources`, `GET /sources/{source_id}` — source browsing/reading used by
  the workspace and agent tools.

**Grounded generation** (`services/generation.py`, `rag/study_prompts.py`).
Evidence is selected deterministically from ready sources (optional source-id
filter, round-robin across sources, bounded chunks/chars), sent to the provider
with versioned JSON prompts (`m2-quiz-v1`, `m2-flashcards-v1`), and validated
server-side: every item must cite chunk IDs from the exact evidence set; MCQ
has exactly 4 distinct options and a 0-based answer index; short questions
carry a reference answer and explanation; fewer items are allowed when
evidence cannot support the request. One retry on malformed/invalid output,
then `ProviderFailure` (502) with nothing persisted. Quiz/questions/cards and
concepts are persisted in one transaction; new cards start in FSRS Learning
state and are due immediately. The demo provider produces deterministic
grounded JSON for the same prompts.

**FSRS review** (`services/fsrs.py`). The `fsrs` library is wrapped in one
module that maps cards to plain JSON-ready fields. Scheduling is deterministic
(fuzzing disabled). State is `1 learning`, `2 review`, `3 relearning`; ratings
are the learner's integers `1 again, 2 hard, 3 good, 4 easy`, recorded in
`reviews` with the resulting interval. The agent cannot rate cards; only the
review endpoint can. `reps`/`lapses` are carried beside the library card.

**Grading and mastery** (`services/grading.py`). MCQ answers are graded
deterministically (0-based option index, letter `A–D`, or exact option text)
as `graded_by="mcq"`. Short answers that match the normalized reference answer
are `graded_by="exact"`; otherwise one model call with `m2-grade-v1`
(`graded_by="model"`, score `0..1`, `correct == score >= 0.6`, one retry then
502 on invalid output). An attempt row is immutable grade evidence. Mastery is
updated in the same transaction as the attempt insert:
`mastery = correct_count / attempt_count` (4 decimals); no endpoint or agent
tool writes mastery without an attempt. The agent's `grade_answer` tool
additionally enforces provenance: the learner's normalized answer must appear
in a user-role message of the current conversation.

**Notes** (`services/study.py`). Content is capped at 4,000 characters and
redacted against configured provider keys plus `secret_redaction_terms`
before storage, for both learner and agent writes. Evidence chunk IDs must
belong to the notebook; agent notes store `created_by="agent"` and `run_id`.

## 7. Study agent (implemented M2)

Full contract: `docs/AGENT.md` (status and as-built notes updated for M2).

`run_agent_chat` (`backend/app/agent/runner.py`) runs one bounded loop inside
one database transaction:

1. Validates the request, loads/creates the conversation, inserts a `running`
   `agent_runs` row, and assembles versioned context (`m2-agent-v1`: system
   prompt, notebook summary, bounded recent history; older tool results are
   replaced by `<result withheld: call again if needed>` while full results
   stay in run-local memory).
2. Calls `Provider.complete()` with the nine typed tool specs. The server
   executes proposed calls through the registry — never the model — enforcing
   per-turn (`4`) and per-run (`12`) tool-call caps, `8` model steps, token
   budget, timeouts, consecutive-error circuit breaker, and one final-output
   repair. Tool results use `{ok: true, result}` / `{ok: false, error: {code,
   message}}`; the notebook is fixed by the server and never taken from tool
   arguments.
3. Validates the final JSON (`kind` in `grounded_answer | study_action |
   study_status | insufficient_evidence`, citations must be in this run's
   evidence registry, inline `[chunk_id]` markers must resolve,
   `grounded_answer` needs at least one citation, `study_action` needs at least
   one successful write tool). Invalid output gets one repair attempt, then a
   terminal `invalid_output` fallback.
4. Persists the run summary (status, result kind, steps, tool calls, tokens,
   latency, sanitized error), `agent_steps`, `tool_calls`, and the user/
   assistant messages (`kind` + `agent_run_id`), then commits; exceptions roll
   back. Trace rows store redacted, bounded summaries and payloads (tool-call
   names/ids, finish reason, content lengths, validation error codes); raw
   invalid model output and full source text are never persisted.

Routes: `POST /api/notebooks/{notebook_id}/agent/chat`,
`GET .../agent/runs`, `GET .../agent/runs/{run_id}` (run summary + ordered
steps + tool calls). `cost_usd` is computed from model-turn tokens only and is
`null` unless both price-per-1M-token settings are configured.

Tools (all notebook-scoped; read/write split): `list_sources`, `search_sources`,
`read_source` (read); `get_progress`, `plan_study_session` (read-only study
planning); `create_quiz`, `create_flashcards` (write study artifacts);
`grade_answer` (writes an attempt only for learner-authored answers);
`write_note` (writes a redacted note).

No orchestration framework; state lives in Postgres; no in-memory state
survives a run.

## 8. Security, privacy, and trust boundaries

- **Secrets.** `.env` is gitignored; Compose passes keys only to `api`. Logs,
  traces, saved notes, and agent messages redact provider keys and configured
  `secret_redaction_terms`. The browser receives only validated content,
  citations, and non-sensitive trace metadata. Health and errors never echo
  secrets.
- **Provider data flow.** Source excerpts and learner questions are sent to the
  configured provider to answer. This is stated in the README. Local embeddings
  are a future option; not required for v0.1.
- **Prompt injection.** Source text is untrusted. Prompts delimit and label
  evidence, instruct the model that evidence is data, and the tool layer never
  exposes environment variables, arbitrary files, or arbitrary URLs. Agent
  tools accept no SQL, URLs, or paths; every ID is validated against the run's
  notebook. Write tools are constrained to the current notebook's validated
  operations. The eval suites include malicious documents and assert injection
  success rate 0.
- **Agent invariants.** The server — not the model — executes tools, enforces
  budgets, validates citations and provenance, and persists traces. The agent
  cannot write mastery (only `grade_answer` creates an attempt, and only for
  an answer that appears in a learner message of the conversation) or rate
  flashcards. Tool-loop state is run-scoped.
- **Web content (M1 URL ingestion).** Fetched URLs are limited to http/https,
  reject private/link-local/loopback targets (SSRF guard), cap redirects, body
  size, and content type.
- **Uploads (M1).** Size cap, type allowlist, no execution of document
  content; extracted text stored as data.
- **Spending (M3).** A `provider_calls` ledger records every provider call
  (chat/embed/complete) with request id, notebook, provider, model,
  input/output/total tokens, cost, latency, and status. Before a heavy route
  reaches the provider, the middleware checks daily caps against the ledger for
  the current UTC day (`DAILY_REQUEST_LIMIT` provider calls,
  `DAILY_TOKEN_LIMIT` tokens, `SPEND_CAP_USD` USD) and fails **closed** (503)
  if the ledger cannot be read. The USD cap is enforced only when both price
  settings are configured and non-zero; without a price table cost is reported
  as "unavailable", never `$0`. Per-IP limits (`RATE_LIMIT_REQUESTS_PER_MINUTE`,
  `RATE_LIMIT_HEAVY_PER_MINUTE`, `RATE_LIMIT_LOGIN_PER_MINUTE`) use an in-process
  sliding window and return 429 with `Retry-After`. Agent runs keep their own
  step/tool-call/token/timeout budgets.
- **Auth (M3).** One shared access code (`DEMO_ACCESS_CODE`, server-side only;
  `AUTH_ENABLED=false` disables auth for local dev/tests). Login compares the
  code with a constant-time check and returns a stateless HMAC-SHA256 bearer
  token (`SESSION_TTL_SECONDS`, default 24h) signed with `SESSION_SECRET`
  (falling back to a derivation from the access code and any provider key;
  set `SESSION_SECRET` in production). The browser holds the token only in an
  HttpOnly cookie set by a Next server action; API requests authenticate with
  `Authorization: Bearer`. There are no user accounts, roles, or per-user
  data: anyone with the code can read/write every notebook and view the
  observability dashboard, so a public demo must not contain sensitive
  sources. Logout is client-side (cookie clear); a stateless token remains
  valid until expiry unless `SESSION_SECRET` rotates. CSRF protection rests on
  `SameSite=Lax` cookies, server actions, and the bearer header (no CSRF token).
  The guard in `web/proxy.ts` is defence-in-depth; the API middleware is
  authoritative and returns 401 with `WWW-Authenticate: Bearer`.
- **Observability and logs (M3).** Every `/api/*` request except health writes
  a bounded `request_events` row (request id, method, path, route template,
  status, latency, error code/message for 5xx, client IP) best-effort with a
  short timeout; recording failures never fail the request. `LOG_JSON=true`
  emits one-line JSON logs with request/route/status/latency/error metadata;
  tokens, access codes, API keys, request bodies, prompts, source text, and
  conversation content are never logged. Error metadata is sanitized/truncated;
  dashboard payloads never include IPs, headers, or bodies. `request_events`
  stores the client IP for diagnostics but it is not exposed in the API
  summary. No automatic retention job runs yet; the 7-day window is a query
  filter only.

## 9. Failure behaviour

| Failure | Behaviour |
| --- | --- |
| Database down | `/api/health` returns 503; web workspace shows an API error panel; readiness fails so Compose/orchestrator can restart. `/api/health/live` still 200 |
| Migration error | API container exits at start; no serving on half-migrated schema |
| Provider error/timeout | Bounded retries in adapter, then HTTP 502 `ProviderFailure`; no message/retrieval trace persisted for the failed turn; server logs the cause without keys |
| Invalid citation from model | Reject/retry (max 2 attempts); if still invalid, HTTP 502 `GroundedAnswerError` — never show or persist unvalidated citations |
| Provider returns refusal | Persisted as a normal assistant message with `insufficient_evidence = true`, canonical refusal text, empty citations |
| Study generation yields no valid items | One retry, then HTTP 502 `ProviderFailure`; no quiz/cards persisted |
| Short-answer grading output invalid | One retry, then HTTP 502 `ProviderFailure`; no attempt or mastery change persisted |
| Flashcard review before due / unknown card | 409 `NotReadyError` / 404 `NotFoundError`; no review row or FSRS change |
| Agent budget exceeded (steps/tokens/time/tools) | Run ends `budget_exceeded` with canonical fallback message; trace + usage persisted |
| Agent final output invalid after repair | Run ends `invalid_output` with canonical fallback; raw invalid output not persisted |
| Agent tool errors / repeated failures | Tool error envelopes recorded; consecutive-error circuit breaker ends the loop; run still traced |
| Provider error during agent run | Bounded adapter retry; run ends `error` with sanitized error code/message, fallback message |
| Web cannot reach API | Library/workspace render `ApiErrorPanel` with a safe message; no blank error page |
| URL is private/invalid or fetch fails | 422 for blocked/invalid URL before insert; source row marked `failed` with a safe error message for fetch failures (201 response) |
| Source has no text/chunks | 422 `InputError` (empty) or 400 `NoSourcesError`/422 no ready evidence on chat |
| Wrong/missing/expired session token | API 401 `WWW-Authenticate: Bearer` (login itself 401 "Invalid access code", generic); signed-out pages 307 to `/login?next=`; signed-in `/login` → safe `next` |
| Login brute force or per-IP burst | 429 with `Retry-After` (login bucket 8/min; general 180/min; heavy 30/min); web renders the safe `detail` message |
| Daily request/token/spend cap reached | Heavy route rejected 429 with `Retry-After` until 00:00 UTC before any provider call; web shows the safe `detail`; spend cap only when prices are configured |
| Usage ledger/database unreadable during cap check | 503 fail closed (`UsageLedgerError`); provider is not called; web shows the safe `detail` |
| Observability disabled or unavailable | `/api/observability/summary` 404 when `OBSERVABILITY_ENABLED=false`; `/observability` renders an `ApiErrorPanel`; data recording failures never break requests |
| Web guard cannot reach API | Proxy fails open; page-level `requireSession`/fetch render `ApiErrorPanel` instead of redirect loop |
| Low memory | Compose limits; no local models; builds run sequentially |

## 10. Deployment (M0–M3)

- `compose.yaml` defines `db` (`pgvector/pgvector:pg17`), `api` (built from
  `./backend`), `web` (built from `./web`), with healthchecks and `depends_on`
  conditions. Host ports: `${WEB_PORT:-3100}`, `${API_PORT:-8100}`,
  `${POSTGRES_PORT:-5433}`, all bound to `127.0.0.1`. Each service has a
  512 MiB memory limit.
- Compose interpolates defaults from `.env` or environment; the stack starts
  with no `.env` for local evaluation using the demo provider. `.env.example`
  documents database, port, BYOK provider, optional M2 token-price, and
  `SECRET_REDACTION_TERMS` variables; empty provider values are ignored
  (`env_ignore_empty`) so a copied example still selects demo mode.
- `api` runs `python -m app.migrate` at container start, then uvicorn on port
  8000. `web` runs Next standalone on 3000 with `API_URL=http://api:8000`;
  its Compose healthcheck probes `/healthz` (no auth path, no API traffic).
- M3 demo operations: `make demo` builds/starts `db` + `api`, seeds the demo
  notebook idempotently (`python -m app.seed` in the API container), then starts
  `web`; `make seed SEED_ARGS=--reset` recreates only the seeded demo notebook.
  Compose defaults enable access-code auth (`AUTH_ENABLED=true`,
  `DEMO_ACCESS_CODE=studyloop-demo`), rate limits, daily caps, JSON logs, and
  observability; override them in `.env`. Keys and the access code reach only
  the `api` container; the web container receives `API_URL` and `COOKIE_SECURE`.
- Public deployment (documented in `docs/DEMO.md` §5, not automated from this
  repo): keep `API_BIND=127.0.0.1` and put a TLS reverse proxy on the same host
  in front of the web port, forwarding to the web service only (never expose
  the API directly); set a strong `DEMO_ACCESS_CODE` and `SESSION_SECRET`,
  `COOKIE_SECURE=true`, `TRUST_PROXY_HEADERS=true` only behind a trusted
  proxy, and configure price settings if a USD cap is wanted. Run one API
  worker only (in-process rate-limit windows assume it).
- CI: `.github/workflows/ci.yml` defines three jobs — `check` (`make setup` +
  `make check`), `integration` (pgvector service + `python -m app.migrate` +
  `pytest -m integration`), and `web-build` (`pnpm build`). The workflow has
  not been executed on GitHub from this environment.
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
only; public demo requires auth, rate limits, and spend caps first. *M3
outcome:* a single shared access code + stateless session gates the demo; there
are still no accounts or per-user data (AD-018). *Revisit:* before any
multi-user feature.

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
`GET /api/conversations/{id}`. *M2 outcome:* the Ask and Assistant threads stay
client-side; the Assistant adds server-backed run history and trace reload
(`GET .../agent/runs`). *Revisit:* explicit conversation selection plus cookie
or query param when thread restoration becomes a real study need.

**AD-015 — FSRS library with deterministic scheduling, integer ratings, and
attempt-derived mastery.** *Why:* spaced repetition should be correct and
reproducible without shipping a home-grown scheduler; mastery must come only
from grade evidence. *Consequence:* `services/fsrs.py` is the only touchpoint
for the `fsrs` library, fuzzing is disabled for test/replay determinism,
ratings are learner integers 1–4, `reviews` records every rating and interval,
and `concept_mastery` is recomputed in the same transaction as each attempt
(`correct_count / attempt_count`). Agent tools cannot write mastery or ratings.
*Revisit:* if measured review load/retention suggests tuning FSRS parameters
or exposing per-deck settings.

**AD-016 — JSON-in-text structured generation and grading with strict server
validation and one retry.** *Why:* quiz, flashcard, grade, and agent-final
contracts need exact server-side validation across OpenAI-compatible providers
without provider-specific structures; extending AD-011 keeps one parsing/retry
pattern. *Consequence:* study prompts are versioned (`m2-quiz-v1`,
`m2-flashcards-v1`, `m2-grade-v1`, `m2-agent-v1`); outputs are parsed and
validated against the exact evidence set/registry; invalid output is retried
once then fails closed with no partial persistence (for agent finals, a
terminal fallback). *Revisit:* if live structured-output/tool modes prove
materially more reliable.

**AD-017 — Agent traces store bounded, redacted summaries; raw output stays
run-local.** *Why:* traces are part of the product (debugging, cost, portfolio
evidence) but must not become a secret/source-text leak or an unbounded second
copy of the corpus. *Consequence:* `tool_calls.arguments`/`result_summary` and
`agent_steps.payload` are redacted/bounded; raw invalid model output lives only
in memory for the repair turn; full source text is referenced by chunk ID;
run token/cost totals count model turns, while generation-tool usage is
recorded in tool-call summaries. *Revisit:* if trace replay/audit requires more
fidelity or token accounting must include nested generation usage.

**AD-018 — Shared access code + stateless HMAC session for the M3 demo, no
accounts.** *Why:* the product stays single-user/local-first, but a public
demo needs a gate without introducing an identity system, session store, or
new dependency; stdlib `hmac`/`hashlib`/`secrets` keeps it small and portable.
*Consequence:* one operator-set code, generic login errors, constant-time
compare, login rate limiting, 24h HMAC token in an HttpOnly cookie; tokens
survive API restarts and are not revocable until expiry (rotate
`SESSION_SECRET` to invalidate all); no roles or per-user isolation; logout is
cookie clearing. *Revisit:* when per-user libraries or per-user rate limits are
needed (real accounts), or when a shared demo needs invite codes/revocation.

**AD-019 — Durable provider-call ledger + fail-closed daily caps; in-process
per-IP windows.** *Why:* spend/token/request caps must be checked against
authoritative usage before provider work, and Postgres is already the only
stateful service (AD-002); adding Redis only for rate limits would be
infrastructure for an unmeasured load. *Consequence:* `provider_calls` ledger
in Postgres backs UTC-day caps (429 + `Retry-After` to midnight, 503 if
unreadable); per-IP sliding windows live in API process memory (single worker,
reset on restart); USD cap enforced only with configured prices; no pricing
table per model; no retention job yet. *Revisit:* before running multiple API
workers or a sustained public demo (move windows to a shared store), and when
provider prices need per-model configuration.

## 12. Open questions and revisit triggers

- **Live BYOK baseline:** no provider key/model was available in the build
  environment; M1, M2, and M3 committed baselines are demo-provider runs, and
  the M2 agent eval uses the demo provider plus scripted fake-model invariants.
  Run live baselines (including the M3 ablation with live embeddings) and the
  human citation/groundedness/grading audits once a key is configured in
  `.env`.
- **Hosted public URL (M3):** the repo contains the hardened demo and the
  deployment recipe (`docs/DEMO.md` §5), but no public URL was deployed from
  this environment. *Trigger:* operator with a domain/TLS proxy and secrets.
- **CI workflow unverified remotely:** `.github/workflows/ci.yml` is written
  but was not run on GitHub here; verify the first push (runner Node 22/pnpm
  version, pgvector service, `make setup`).
- **Session revocation:** stateless tokens remain valid until expiry or
  `SESSION_SECRET` rotation; access-code rotation alone does not revoke
  outstanding tokens. Add a denylist/rotation policy if the demo is shared
  beyond a controlled audience.
- **Analytics retention and IP data:** `request_events`/`provider_calls` grow
  without a retention job, and `request_events.client_ip` is stored for
  diagnostics (not exposed by the summary API). Add retention/pruning and
  decide on hashing if the demo is long-lived or privacy-sensitive.
- **USD accounting:** spend cap and `cost_usd` remain unavailable unless both
  price settings are configured; no per-model price table or budget alerts
  exist yet.
- **Demo quality bounds:** the demo provider is deterministic plumbing, not a
  quality model; quiz/card variety, short-answer grading agreement, and agent
  task success under a live model are unmeasured. Do not read demo numbers as
  model quality.
- **Agent cost accounting:** run totals include model turns only; generation
  calls made through tools (`create_quiz`, `create_flashcards`, `grade_answer`)
  record usage in trace summaries but are not added to `agent_runs` totals.
  Decide whether to charge nested usage once live costs are measured.
- **Thread restoration:** Ask and Assistant visible threads remain client
  state; server-backed run history exists for the Assistant. Revisit explicit
  conversation selection/restoration later.
- **FSRS calibration:** defaults are library defaults with fuzzing disabled;
  retention tuning, per-concept scheduling, and review load are unmeasured.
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
