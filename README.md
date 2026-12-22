# StudyLoop

A self-hosted study workspace that turns your own documents into grounded
answers, active-recall quizzes and flashcards, spaced review, and a bounded,
traced study agent. Bring your own model key; run it in Docker on a laptop.

StudyLoop is also an AI-engineering portfolio project: the point is not only
"chat with your PDFs", but retrieval that is evaluated, citations that are
validated on the server, refusals when evidence is missing, and an agent whose
tool permissions and limits are written down and tested.

> **Status: M0 foundation complete (2026-12-21).**
> What runs today: a three-service Docker Compose stack (Postgres 17 +
> pgvector, FastAPI API, Next.js web), baseline schema + migration runner, and
> a working health vertical (web status page reads API health, API checks the
> database). Ingestion, retrieval, grounded chat, quizzes, and the study agent
> are specified in `docs/` and scheduled in `ROADMAP.md`; **no LLM calls exist
> yet**.

![StudyLoop M0 status page](docs/screenshot-m0.jpg)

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

## What works today (M0)

| Capability | State |
| --- | --- |
| Compose stack: `db` (Postgres 17 + pgvector), `api` (FastAPI), `web` (Next.js) | Works |
| Baseline schema (`notebooks`, `sources`, `chunks`, `chunk_embeddings`) + idempotent migration runner | Works |
| `GET /api/health/live`, `GET /api/health` (DB check, 200/503) | Works |
| Web status page showing API + database state | Works |
| Offline unit tests, ruff lint/format, TypeScript typecheck, web production build | Works (`make check`) |
| Compose smoke test + DB-backed integration test | Works (`make smoke`, `make test-integration`) |
| Ingestion, embeddings, retrieval, grounded chat | M1 (designed, not built) |
| Quiz/flashcard scheduling, study agent | M2 (designed, not built) |

Design contracts already in the repo: `ROADMAP.md` (milestones, non-goals,
experiments), `AGENTS.md` (rules for coding agents), `docs/ARCHITECTURE.md`
(components, schema, trust boundaries, decisions), `docs/AGENT.md` (tool
contract, budgets, citation validation, injection model),
`docs/EVALUATION.md` (dataset, metrics, reporting protocol).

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
cp .env.example .env      # optional: defaults are enough for a local run
make up                   # build + start db, api, web (first run pulls images)
make smoke                # checks both health endpoints and the web page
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

### Development commands

| Command | What it does |
| --- | --- |
| `make setup` | `uv sync` in `backend/`, `pnpm install` in `web/` |
| `make lint` | ruff check + ruff format check |
| `make test` | backend unit tests, offline (no keys, no network) |
| `make typecheck` | TypeScript `tsc --noEmit` |
| `make check` | lint + unit tests + typecheck |
| `make test-integration` | DB-backed pytest against the running Compose `db` |
| `make up` / `down` / `logs` / `ps` | Compose lifecycle |
| `make smoke` | curl health endpoints + web page |

Run the API locally without Compose:
```bash
cd backend && uv sync && uv run uvicorn app.main:app --reload --port 8100
```
Run the web app locally: `cd web && pnpm install && pnpm dev` (expects the API
at `http://127.0.0.1:8100` unless `API_URL` is set).

## Bring your own key (BYOK)

StudyLoop does not ship or host provider credentials. M1 will read an
OpenAI-compatible provider endpoint and key from `.env` (see the commented
`LLM_*` and `EMBEDDING_*` entries in `.env.example`):

- Keys are passed to the `api` container only, never to `web`, never to the
  browser, and never logged or traced.
- Source excerpts and questions are sent to the configured provider to produce
  answers and embeddings; that is the data flow of the product.
- **M0 makes no provider calls** — the variables are documented placeholders
  until the M1 adapter lands.

## Architecture at a glance

```
 Browser ──▶ web (Next.js, :3100) ──▶ api (FastAPI, :8100) ──▶ db (Postgres 17 + pgvector)
                                              │
                                              └──▶ provider adapter (M1, OpenAI-compatible, BYO key)
```

- Full component/schema/trust-boundary notes: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
- Study agent contract: [`docs/AGENT.md`](docs/AGENT.md).
- Evaluation protocol: [`docs/EVALUATION.md`](docs/EVALUATION.md).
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
| **M1 Grounded retrieval + eval** | Ingest sources, hybrid retrieval, cited answers with refusal, eval CLI + baseline report | Next |
| **M2 Active recall + study harness** | Quizzes, FSRS review, mastery, bounded traced agent loop | Planned |
| **M3 Portfolio hardening** | Public demo behind auth/limits, experiments + ablations, README case study, CI gate | Planned |

Full scope, acceptance criteria, non-goals, experiment backlog (E1–E6), and
risks: [`ROADMAP.md`](ROADMAP.md). Milestone estimates are rough (about 1–2
focused weekends each, inferred, not measured).

## Repository layout

```
backend/            FastAPI service, migrations, tests (Python 3.12, uv)
  app/              config, db, main, api/health, migrate.py
  migrations/       0001_init.sql (append-only)
  tests/            unit tests; integration tests gated by env
web/                Next.js 16 App Router UI (TypeScript strict, pnpm)
  app/              layout, status page, styles
docs/               ARCHITECTURE, AGENT (study-agent contract), EVALUATION, DESIGN
evals/              M1: dataset, runner, reports (planned)
compose.yaml        db + api + web
Makefile            setup, check, up/down, smoke, integration
.env.example        documented configuration; .env is gitignored
```

## Non-goals for v0.1

No multi-tenant auth or billing, no LMS/SCORM admin, no audio overviews or
slide generation, no local model inference/training, no general-purpose
document chat beyond studying, and no social features before the study loop is
proven. See `ROADMAP.md`.

## Status and limitations (honest notes)

- This is the foundation milestone: the status page is flat and static by design
  (see [`docs/DESIGN.md`](docs/DESIGN.md)) and no study feature is usable yet.
  The roadmap's ordering (retrieval + eval before agent) is intentional. No
  dark theme in M0.
- No evaluation numbers exist yet; the protocol and gates are defined in
  `docs/EVALUATION.md`.
- Built and verified on a single 7.5 GiB Linux laptop; no GPU is required or
  used. The stack is designed to run with roughly 1.5 GiB of container memory
  (limit sum: 3 × 512 MiB) and avoids extra infrastructure.
- No license has been chosen yet.
