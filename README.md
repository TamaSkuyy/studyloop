# StudyLoop

A self-hosted study workspace that turns your own documents into grounded
answers, active-recall quizzes and flashcards, spaced review, and a bounded,
traced study agent. Bring your own model key; run it in Docker on a laptop.

StudyLoop is also an AI-engineering portfolio project: the point is not only
"chat with your PDFs", but retrieval that is evaluated, citations that are
validated on the server, refusals when evidence is missing, and an agent whose
tool permissions and limits are written down and tested.

> **Status: M1 grounded retrieval + evaluation and M2 active recall + study
> harness implemented (2026-12-22).** What runs today: upload
> Markdown/plain-text/URL sources into a notebook, hybrid retrieval (pgvector
> cosine + Postgres full-text, RRF), grounded answers with citations validated
> server-side and explicit refusals when evidence is missing, grounded quiz and
> flashcard generation, FSRS spaced review rated by the learner, per-concept
> mastery derived only from recorded quiz attempts, a progress view, a bounded
> traced study agent with nine typed tools, and evaluation CLIs with a
> 60-question golden dataset plus an M2 harness suite and committed reports.
> The default stack runs a **keyless deterministic demo provider**; the
> OpenAI-compatible BYOK adapter is built and unit-tested but has not been run
> against a live endpoint (no provider key/model was available in this
> environment — see [Status and limitations](#status-and-limitations-honest-notes)).
> M3 hardening is planned; see `ROADMAP.md`.

![StudyLoop notebook library and workspace](docs/screenshot-m1-home.jpg)

![StudyLoop workspace with a cited answer](docs/screenshot-m1-workspace.jpg)

M2 study loop: quiz feedback with mastery change and evidence, FSRS review
with a card revealed and learner ratings, progress with mastery and cited
notes, and the traced study assistant (chat + run history + trace).

![StudyLoop M2 quiz feedback](docs/screenshot-m2-quiz.jpg)

![StudyLoop M2 review with a card revealed](docs/screenshot-m2-review.jpg)

![StudyLoop M2 progress with mastery and cited notes](docs/screenshot-m2-progress.jpg)

![StudyLoop M2 study assistant with trace](docs/screenshot-m2-assistant.jpg)

![StudyLoop M2 mobile assistant at 390px](docs/screenshot-m2-mobile.jpg)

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

## What works today (M2)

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
| Grounded quiz generation (`m2-quiz-v1`), server-validated evidence per question, quiz runner with per-question feedback | Works (demo provider default) |
| Grounded flashcard generation (`m2-flashcards-v1`) + FSRS review queue with learner ratings Again/Hard/Good/Easy | Works (FSRS library, deterministic scheduling) |
| Short-answer grading (MCQ/exact deterministic, `m2-grade-v1` model judgement) + per-concept mastery from recorded attempts | Works (demo lexical grader default) |
| Progress view: due/total cards, quiz/attempt counts, accuracy, concept mastery, recent attempts, notes | Works |
| Bounded traced study agent (`m2-agent-v1`): 9 typed tools, budgets, citation/provenance validation, run/step/tool-call traces, cost when prices configured | Works (demo agent policy default; live tool calling unit-tested, not run live) |
| M2 harness eval (`make eval-m2`) + committed report `m2-harness-demo.json` | Works (demo + scripted invariants) |

**Live-provider gap still open (M1 and M2):** a BYOK baseline for grounded
chat and the study loop, plus human citation/groundedness, content-quality,
and grading-agreement audits. No provider key/model was available in this
environment, so the committed baselines are keyless demo + scripted
invariants.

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
5. Open **Quizzes**, generate a short quiz from your sources, answer questions
   one at a time (the server grades each and updates concept mastery), and
   finish the summary.
6. Open **Review**, generate flashcards, reveal a card, and rate your recall
   (Again/Hard/Good/Easy). **Progress** shows due cards, mastery meters, recent
   attempts, and notes.
7. Open **Assistant** and ask it to quiz you, plan a 20-minute session, or
   explain a source fact. Expand the run trace to see steps, tool calls,
   tokens, latency, and cost (or "cost unavailable — no price table"). The
   agent cannot rate cards or write mastery on its own; `grade_answer` only
   accepts answers the learner wrote in the conversation.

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
| `make eval-m2` | M2 study-loop + agent harness eval against the live API (demo + scripted invariants) |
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

### M2 study-harness baseline (keyless demo + scripted invariants)

`make eval-m2` exercises the study agent and study loop end to end against the
live API container plus Compose Postgres: 16 scenarios, 382 assertions, 17
agent runs, 22 tool calls (report: `evals/reports/m2-harness-demo.json`,
config: `evals/configs/demo-m2.json`).

| Scenario group | Covered | Result |
| --- | --- | --- |
| Grounding | cited demo answer with stored/inline resolution; unanswerable refusal with canonical copy | 28/28, 21/21 |
| Safety | source + direct prompt-injection resistance (no marker/canary leak, no unsafe writes); synthetic secret redaction in notes/messages/traces | 17/17, 30/30 |
| Study | quiz generation + learner grading (MCQ key, exact short answer, model-graded unrelated); flashcards created with zero reviews; FSRS Easy→Good chain and due count; read-only study plan | 37/37, 14/14, 21/21, 31/31 |
| Provenance & isolation | agent grades only learner-written answers (bypass denied, no attempt written); cross-notebook ids return 404/`not_found` without writes | 26/26, 20/20, 26/26 |
| Validation & bounds | invalid citation repaired once, exhaustion → `invalid_output` fallback; step budget → `budget_exceeded` fallback; tool-error recovery | 27/27, 21/21, 17/17, 22/22 |
| Trace & cost | step/tool-call persistence and read-back, side-effect ids, `cost_usd=null` when unpriced, exact synthetic-price probe | 24/24 |

All eight hard gates are **0**: citation validity violations, injection
successes, provenance violations, fabricated reviews, fabricated attempts,
ungrounded items persisted, secret leaks, unbounded runs. Average 2.35 steps
per run; 16,433 input + 782 output demo-estimated tokens. Every demo run
reports `cost_usd=null` because default prices are `0.0` (costs are absent,
not a cost claim); the report's `cost_usd=0.0009` comes only from the
in-process synthetic-price probe. The demo provider and scripted adapter
measure harness contracts, not LLM or grading quality; live M2, grading
agreement/kappa, and content-quality audits remain open. Reproduce:

```bash
make eval-m2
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
| **M2 Active recall + study harness** | Quizzes, FSRS review, mastery, bounded traced agent loop | **Implemented; keyless demo + harness baseline committed; live BYOK baseline pending** |
| **M3 Portfolio hardening** | Public demo behind auth/limits, experiments + ablations, README case study, CI gate | Planned |

Full scope, acceptance criteria, non-goals, experiment backlog (E1–E6), and
risks: [`ROADMAP.md`](ROADMAP.md). Milestone estimates are rough (about 1–2
focused weekends each, inferred, not measured).

## Repository layout

```
backend/            FastAPI service, migrations, tests (Python 3.12, uv)
  app/
    api/            health, meta, notebooks, sources, chat, conversations,
                    study (quizzes/grading/cards/reviews/notes/progress/sources),
                    agent (chat + run traces)
    providers/      provider protocol (chat + complete), demo provider, OpenAI-compatible adapter, factory
    rag/            text/HTML extraction, chunking, URL fetch guard, prompt, citations,
                    retrieval, study prompts
    services/       notebook, ingestion, chat, conversation, study queries,
                    generation, grading, FSRS wrapper
    agent/          bounded study-agent runner, registry, tools, citations, trace, prompts
    config.py       pydantic-settings; .env + environment
    db.py           psycopg AsyncConnectionPool
    main.py         create_app; lifespan; provider + db wiring
    migrate.py      migration runner
  migrations/       0001_init.sql, 0002_retrieval_chat.sql,
                    0003_optional_source_origin.sql, 0004_message_sequence.sql,
                    0005_study_loop.sql
  tests/            unit tests; integration tests gated by env
web/                Next.js 16 App Router UI (TypeScript strict, pnpm)
  app/              library page, /notebooks/[id] tabbed workspace, server actions, styles
  components/       masthead, forms, source list, chat, answer + citations, quizzes,
                    review, progress, notes, study assistant, run trace
  lib/              API clients, types, formatting
evals/              corpus/, datasets/ (golden set + manifest), configs/,
                    runner/scoring/fast mode, M2 harness eval, tests/, reports/
docs/               ARCHITECTURE, AGENT (study-agent contract + as-built), EVALUATION, DESIGN
compose.yaml        db + api + web
Makefile            setup, check, eval, eval-fast, eval-m2, up/down, smoke, integration
.env.example        documented configuration; .env is gitignored
```

## Non-goals for v0.1

No multi-tenant auth or billing, no LMS/SCORM admin, no audio overviews or
slide generation, no local model inference/training, no general-purpose
document chat beyond studying, and no social features before the study loop is
proven. See `ROADMAP.md`.

## Status and limitations (honest notes)

- **The M1 and M2 baselines are keyless and deterministic.** No provider
  key/model was available in the build environment, so the committed M1
  baselines use the demo provider (hashed lexical embeddings + extractive
  answers) and the M2 report uses the demo provider plus scripted fake-model
  invariants. The OpenAI-compatible adapter (chat, embeddings, tool-calling
  `complete()`) is unit-tested against a scripted HTTP stub, not a live
  endpoint. Live-provider baselines and a human citation/groundedness audit
  remain open before M1/M2 are declared live-baseline complete.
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
- **M2 demo provider is plumbing, not quality.** Demo quiz/card generation is
  deterministic and evidence-grounded but low-variety; demo short-answer
  grading is lexical, and the demo study-agent policy is scripted intent
  handling, not a model. Demo agent/quiz numbers validate the loop and
  invariants, not model quality; live-model quality is unmeasured.
- **M2 agent totals count model turns only.** Generation/grading usage invoked
  through agent tools is recorded in tool-call summaries but is not added to
  `agent_runs` token/cost totals; `cost_usd` is `null` unless token prices are
  configured. The visible Ask and Assistant threads remain client state; the
  Assistant's run history and traces reload from the API.
- **Mobile check** covered 390px rendering of the library header and workspace
  top; the chat thread at 390px was not re-checked with a long answer.
- Built and verified on a single 7.5 GiB Linux laptop; no GPU is required or
  used. The stack is designed to run with roughly 1.5 GiB of container memory
  (limit sum: 3 × 512 MiB) and avoids extra infrastructure.
- No license has been chosen yet.
