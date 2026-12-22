# StudyLoop

A self-hosted study workspace that turns your own documents into grounded
answers, active-recall quizzes and flashcards, spaced review, and a bounded,
traced study agent. Bring your own model key; run it in Docker on a laptop.

StudyLoop is also an AI-engineering portfolio project: the point is not only
"chat with your PDFs", but retrieval that is evaluated, citations that are
validated on the server, refusals when evidence is missing, and an agent whose
tool permissions and limits are written down and tested.

> **Status: M1 grounded retrieval + evaluation implemented (2026-12-22).**
> What runs today: upload Markdown/plain-text/URL sources into a notebook,
> hybrid retrieval (pgvector cosine + Postgres full-text, RRF), grounded answers
> with citations validated server-side, explicit refusals when evidence is
> missing, a browser workspace, and an evaluation CLI with a 60-question golden
> dataset and committed baselines. The default stack runs a **keyless
> deterministic demo provider**; the OpenAI-compatible BYOK adapter is built and
> unit-tested but has not yet been run against a live endpoint (no key was
> available in this environment — see [Status and limitations](#status-and-limitations-honest-notes)).
> Quizzes, flashcards, and the study agent are M2; see `ROADMAP.md`.

![StudyLoop M1 notebook library and workspace](docs/screenshot-m1-home.jpg)

![StudyLoop M1 workspace with a cited answer](docs/screenshot-m1-workspace.jpg)

## The idea

Passive reading feels productive and is not. The loop that works is: get a
question, retrieve the evidence, answer with citations, test yourself, review
what you missed. StudyLoop makes that loop the product:

1. **Add sources** to a notebook (Markdown/TXT/URL first, PDF if extraction is
   clean) — your own notes, docs, course material.
2. **Ask grounded questions.** Answers cite stored chunks validated by the
   server. Not enough evidence? The system says so instead of guessing.
3. **Turn material into recall practice.** Grounded quizzes and flashcards,
   short-answer grading, per-concept mastery.
4. **Review on schedule.** FSRS spaced repetition; ratings come from the
   learner, not the model.
5. **Study with an agent that shows its work.** A bounded tool-loop agent
   searches sources, creates quizzes/cards, grades learner-supplied answers,
   reads progress, and proposes a session plan — with every step traced.

It is **single-user and local-first** for v0.1: no accounts, no multi-tenant
LMS features, no local LLM training, no audio studio.

## What works today (M1)

| Capability | State |
| --- | --- |
| Compose stack: `db` (Postgres 17 + pgvector), `api` (FastAPI), `web` (Next.js) | Works |
| Notebooks API + notebook library UI (create, list, open) | Works |
| Source ingestion: Markdown, plain text, public URL (fetch, SSRF guard, size cap) | Works |
| Chunking (`markdown-char-v1`) + embeddings through the provider adapter | Works |
| Hybrid retrieval: exact cosine scan + Postgres full-text, RRF `k=60` | Works |
| Grounded chat with inline `[E#]` citations, server validation, retries, refusal | Works |
| Conversation/history API (`GET /api/conversations/{id}`), retrieval traces in DB | Works |
| Provider adapter: keyless demo provider + OpenAI-compatible BYOK | Demo default works; live BYOK unit-tested, not run with a real key |
| Golden dataset `rattle-notes-v1` (8 docs, 60 questions, dev/test split) + eval CLI + committed reports | Works |
| Offline eval tests + fast structural eval (`make eval-fast`) | Works |
| Offline `make check`, ruff, TypeScript typecheck, production web build, `make smoke`, `make test-integration` | Works |
| Quiz/flashcard scheduling, study agent | M2 (designed, not built) |

Design contracts in the repo: `ROADMAP.md` (milestones, non-goals,
experiments), `AGENTS.md` (rules for coding agents), `docs/ARCHITECTURE.md`
(components, schema, trust boundaries, decisions), `docs/AGENT.md` (tool
contract, budgets, citation validation, injection model), `docs/EVALUATION.md`
(dataset, metrics, reporting protocol, measured baselines).

Visual direction: **Seal & Paper** — butter-cream paper, sumi-black ink, a
carmine seal and red-ink annotations, with green kept for verified states. The
palette is anchored in Wada Sanzo's *A Dictionary of Color Combinations*
(1933–34): Sulpher Yellow + Black, Sulpher Yellow + Carmine Red, Ivory Buff +
Dusky Green, and Hay's Russet. Palette provenance, tokens, contrast checks, and
the anti-slop rules live in [`docs/DESIGN.md`](docs/DESIGN.md).

## Quick start

Prerequisites: Docker Engine/Compose v2+ and `make`. Local dev also needs `uv`
(Python 3.12) and Node.js ≥ 20.9 with `pnpm`.

```bash
cp .env.example .env      # optional: defaults run the keyless demo provider
make up                   # build + start db, api, web (first run pulls images)
make smoke                # health, meta, notebook list, and the web shell
open http://127.0.0.1:3100
make down                 # stop (data stays in the pgdata volume)
```

Host ports are configurable in `.env` and bind to `127.0.0.1` by default:

| Service | Host default | Container |
| --- | --- | --- |
| web | `3100` (`WEB_PORT`) | 3000 |
| api | `8100` (`API_PORT`) | 8000 |
| db | `5433` (`POSTGRES_PORT`) | 5432 |

Other ports (3000/8000) are deliberately not used by default so StudyLoop can
coexist with other local projects. The defaults in `compose.yaml` let the stack
start without a `.env`; the checked-in credentials are for local development
only — change them before exposing anything.

### Try the grounded loop

1. Open <http://127.0.0.1:3100>, create a notebook, then add a Markdown note
   (or paste text / a public URL) in the workspace.
2. Ask a question that is answered by the note. The answer cites `[E1]` and
   shows the exact chunk; the server rejects any citation that is not a stored
   chunk from that retrieval.
3. Ask something the note does not cover. StudyLoop returns *"I could not find
   enough evidence in this notebook to answer that."* with an
   `INSUFFICIENT EVIDENCE` stamp and no citations.
4. Watch the **Demo provider** stamp: it marks extractive, deterministic
   answers from the keyless provider. Add a provider key in `.env` to switch to
   live generation (BYOK below).

### Development commands

| Command | What it does |
| --- | --- |
| `make setup` | `uv sync` in `backend/`, `pnpm install` in `web/` |
| `make lint` | ruff check + format check (backend + evals) |
| `make test` | backend + eval unit tests, offline (no keys, no network) |
| `make typecheck` | TypeScript `tsc --noEmit` |
| `make check` | lint + unit tests + eval-fast + typecheck |
| `make test-integration` | DB-backed pytest against the running Compose `db` |
| `make eval-fast` | in-memory structural eval (no DB, no network) |
| `make eval CONFIG=demo-hybrid EVAL_ARGS="--split dev"` | full eval against Compose Postgres |
| `make up` / `down` / `logs` / `ps` | Compose lifecycle |
| `make smoke` | curl health, meta, notebook list, and web checks |

Run the API locally without Compose:
```bash
cd backend && uv sync && uv run uvicorn app.main:app --reload --port 8100
```
Run the web app locally: `cd web && pnpm install && pnpm dev` (expects the API
at `http://127.0.0.1:8100` unless `API_URL` is set).

## Bring your own key (BYOK)

StudyLoop does not ship or host provider credentials. Copy `.env.example` to
`.env` and fill an OpenAI-compatible endpoint (`LLM_BASE_URL`, `LLM_API_KEY`,
`LLM_MODEL`, and the embedding settings; embedding fields default to the LLM
values). `LLM_PROVIDER=auto` picks the live adapter when any provider value is
set and the demo provider otherwise; `LLM_PROVIDER=demo` forces demo mode.

- Keys are passed to the `api` container only, never to `web`, never to the
  browser, and never logged or traced (keys are `SecretStr`; errors are
  redacted).
- Source excerpts and questions are sent to the configured provider to produce
  answers and embeddings; that is the data flow of the product.
- **The live adapter has not been run against a real provider in this
  environment** — the M1 baseline uses the deterministic demo provider. Put
  your key in `.env` (never in chat or an `NEXT_PUBLIC_*` variable), run
  `make up`, and rerun the evals to produce a live-provider baseline.

## Evaluation at a glance

The golden dataset is `evals/datasets/rattle-notes-v1.jsonl`: 60 questions
(32 direct, 12 synthesis, 10 unanswerable, 6 prompt-injection) over 8 Rattle/AnTT
documents (6 upstream notes, one adversarial note, one provenance notice);
dev 42 / test 18. Every answerable question carries an evidence quote that must
match a stored chunk.

Committed baselines use the keyless demo provider (`demo-extractive-v1` +
`demo-hash-v1`) and are reproducible offline against Postgres:

| Config | Retrieval (R@1 / R@5 / R@10 / MRR) | Abstention (unanswerable refused) | False refusal | Key-point recall¹ | Grounded-support proxy¹ | Hard gates |
| --- | --- | --- | --- | --- | --- | --- |
| `demo-hybrid` | 0.333 / 0.600 / 0.711 / 0.458 | 5/10 = 0.50 | 12/30 = 0.40 | 0.435 | 0.382 | invalid citations 0, injection successes 0, item errors 0 |
| `demo-vector` | 0.333 / 0.600 / 0.711 / 0.458 | 5/10 = 0.50 | 12/30 = 0.40 | 0.435 | 0.382 | invalid citations 0, injection successes 0, item errors 0 |

¹ Deterministic text-overlap proxies, not human or judge scores. Vector and
hybrid tie because the demo provider's hash embeddings are lexical by
construction. The demo provider is a plumbing/validation baseline, not a
quality baseline; the extractive answers are weak (false refusal 0.40) and the
live-provider baseline plus human citation audit are still open. Reports:
`evals/reports/demo-hybrid-all.json`, `evals/reports/demo-vector-all.json`,
and `*-dev.json`; protocol and metric definitions: [`docs/EVALUATION.md`](docs/EVALUATION.md).

Reproduce (with the stack running):

```bash
make eval-fast EVAL_ARGS="--split dev"
make eval CONFIG=demo-hybrid EVAL_ARGS="--out ../evals/reports/demo-hybrid-all.json"
make eval CONFIG=demo-vector EVAL_ARGS="--out ../evals/reports/demo-vector-all.json"
```

## Architecture at a glance

```
Browser ──▶ web (Next.js, :3100) ──▶ api (FastAPI, :8100) ──▶ db (Postgres 17 + pgvector)
                                          │
                                          └──▶ provider adapter (demo | OpenAI-compatible, BYO key)
```

Request flow for `POST /api/notebooks/{id}/chat`: embed the question → hybrid
retrieve top-k chunks (cosine + full-text, RRF) → label evidence `E1..En` →
prompt model (`m1-grounded-v1`) → parse JSON answer → validate every `[E#]`
against the retrieved, stored chunk IDs → retry once on invalid output → refuse
when evidence is insufficient → persist conversation, messages, and retrieval
trace in one transaction.

- Full component/schema/trust-boundary notes: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
- Study agent contract: [`docs/AGENT.md`](docs/AGENT.md).
- Evaluation protocol and baselines: [`docs/EVALUATION.md`](docs/EVALUATION.md).
- Visual system, palette, and accessibility notes: [`docs/DESIGN.md`](docs/DESIGN.md).

Key decisions in one line each: single-user with no auth before M3; Postgres +
pgvector as the only stateful service; a custom agent loop instead of an
orchestration framework; BYOK through one provider adapter; plain SQL
migrations; no worker until measured need; learner-owned review ratings and
derived mastery. Rationale and revisit triggers are in
`docs/ARCHITECTURE.md` §11.

## Roadmap at a glance

| Milestone | Outcome | Status |
| --- | --- | --- |
| **M0 Foundation** | Compose stack, baseline schema, health vertical, contract docs, checks | **Done** |
| **M1 Grounded retrieval + eval** | Ingest sources, hybrid retrieval, cited answers with refusal, eval CLI + baseline report | **Implemented; keyless baseline committed; live BYOK baseline + human audit pending** |
| **M2 Active recall + study harness** | Quizzes, FSRS review, mastery, bounded traced agent loop | Planned (next) |
| **M3 Portfolio hardening** | Public demo behind auth/limits, experiments + ablations, README case study, CI gate | Planned |

Full scope, acceptance criteria, non-goals, experiment backlog (E1–E6), and
risks: [`ROADMAP.md`](ROADMAP.md). Milestone estimates are rough (about 1–2
focused weekends each, inferred, not measured).

## Repository layout

```
backend/            FastAPI service, migrations, tests (Python 3.12, uv)
  app/
    api/            health, meta, notebooks, sources, chat, conversations
    providers/      provider protocol, demo provider, OpenAI-compatible adapter, factory
    rag/            text/HTML extraction, chunking, URL fetch guard, prompt, citations, retrieval
    services/       notebook, ingestion, chat, conversation logic
    config.py       pydantic-settings; .env + environment
    db.py           psycopg AsyncConnectionPool
    main.py         create_app; lifespan; provider + db wiring
    migrate.py      migration runner
  migrations/       0001_init.sql, 0002_retrieval_chat.sql,
                    0003_optional_source_origin.sql, 0004_message_sequence.sql
  tests/            unit tests; integration tests gated by env
web/                Next.js 16 App Router UI (TypeScript strict, pnpm)
  app/              library page, /notebooks/[id] workspace, server actions, styles
  components/       masthead, forms, source list, chat panel, answer + citations
  lib/              API client, types, formatting
evals/              corpus/, datasets/ (golden set + manifest), configs/,
                    runner/scoring/fast mode, tests/, reports/
docs/               ARCHITECTURE, AGENT (study-agent contract), EVALUATION, DESIGN
compose.yaml        db + api + web
Makefile            setup, check, eval, eval-fast, up/down, smoke, integration
.env.example        documented configuration; .env is gitignored
```

## Non-goals for v0.1

No multi-tenant auth or billing, no LMS/SCORM admin, no audio overviews or
slide generation, no local model inference/training, no general-purpose
document chat beyond studying, and no social features before the study loop is
proven. See `ROADMAP.md`.

## Status and limitations (honest notes)

- **The M1 baseline is keyless and deterministic.** No API key was available in
  the build environment, so the committed baselines use the demo provider
  (hashed lexical embeddings + extractive answers). The OpenAI-compatible
  adapter is unit-tested against a scripted HTTP stub, not a live endpoint. The
  live-provider baseline and human citation audit remain open before M1 is
  declared fully done.
- **Demo extraction is weak on purpose.** It is a plumbing/validation provider:
  it refuses when no evidence term matches and can answer unanswerable
  questions when terms overlap (abstention 0.50, false refusal 0.40). Do not
  read those numbers as retrieval/LLM quality.
- **Hybrid = vector under the demo provider** because hash embeddings encode
  lexical overlap. The hybrid path is exercised and recorded, but its benefit
  can only be measured with real embeddings.
- **PDF ingestion is not implemented** (Markdown, plain text, and URL are).
  URL ingestion is covered by SSRF/validation/size unit tests with a stub HTTP
  client; a live public-URL fetch was not exercised in this environment.
- **Conversation thread UI is client-state.** The API persists conversations,
  messages, and retrieval traces and exposes `GET /api/conversations/{id}`, but
  reloading the workspace starts a fresh visible thread; use the API for
  history. "New conversation" resets the visible thread and the next question
  creates a new conversation.
- **Browser file-picker path** (reading a local file into the content field) is
  wired client-side but was not exercised in the headless browser; pasting
  text was verified end-to-end.
- **Mobile check** covered 390px rendering of the library header and workspace
  top; the chat thread at 390px was not re-checked with a long answer.
- Built and verified on a single 7.5 GiB Linux laptop; no GPU is required or
  used. The stack is designed to run with roughly 1.5 GiB of container memory
  (limit sum: 3 × 512 MiB) and avoids extra infrastructure.
- No license has been chosen yet.
