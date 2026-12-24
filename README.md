# StudyLoop

[![CI](https://github.com/TamaSkuyy/studyloop/actions/workflows/ci.yml/badge.svg)](https://github.com/TamaSkuyy/studyloop/actions/workflows/ci.yml)

Public repository: <https://github.com/TamaSkuyy/studyloop>.

A self-hosted study workspace that turns your own documents into grounded
answers, active-recall quizzes and flashcards, spaced review, and a bounded,
traced study agent. Bring your own model key; run it in Docker on a laptop.

StudyLoop is also an AI-engineering portfolio project: the point is not only
"chat with your PDFs", but retrieval that is evaluated, citations that are
validated on the server, refusals when evidence is missing, and an agent whose
tool permissions and limits are written down and tested.

> **Status: M1 grounded retrieval + evaluation, M2 active recall + study
> harness, and M3 portfolio hardening implemented (2026-12-23).** What runs
> today: upload Markdown/plain-text/URL sources into a notebook, hybrid
> retrieval (pgvector cosine + Postgres full-text, RRF), grounded answers with
> citations validated server-side and explicit refusals when evidence is
> missing, grounded quiz and flashcard generation, FSRS spaced review rated by
> the learner, per-concept mastery derived only from recorded quiz attempts, a
> progress view, a bounded traced study agent with nine typed tools, evaluation
> CLIs with a 60-question golden dataset plus M2 harness and M3 ablation
> suites, a shared-access-code demo behind rate limits, daily token/request
> caps, optional USD spend caps, request/provider-call accounting logged to
> Postgres and shown on an operator dashboard, a one-command seeded demo, CI,
> and committed reports. The default stack runs a **keyless deterministic demo
> provider**; the OpenAI-compatible BYOK adapter is built and unit-tested but
> has not been run against a live endpoint (no provider key/model was available
> in this environment — see
> [Status and limitations](#status-and-limitations-honest-notes)). The hosted
> public URL remains a deployment step for the operator: this repo was built
> and verified locally; see [`docs/DEMO.md`](docs/DEMO.md) for the deployment
> recipe and the 58-second walkthrough.

![StudyLoop notebook library](docs/screenshot-m1-home.jpg)

![StudyLoop workspace with a cited answer](docs/screenshot-m1-workspace.jpg)

Screens use the full browser width with fluid gutters on a single paper sheet;
development-stage labels are gone from the UI (no milestone stamps, no "Demo
provider" placeholder — the keyless provider reads **Local provider** in a
neutral ink stamp). The M2 study loop:

![StudyLoop M2 quiz feedback](docs/screenshot-m2-quiz.jpg)

![StudyLoop M2 review with a card revealed](docs/screenshot-m2-review.jpg)

![StudyLoop M2 progress with mastery and cited notes](docs/screenshot-m2-progress.jpg)

![StudyLoop M2 study assistant with trace](docs/screenshot-m2-assistant.jpg)

![StudyLoop M2 mobile assistant at 390px](docs/screenshot-m2-mobile.jpg)

M3 hardening: the access-code login, the seeded library and workspace, a
graded quiz attempt, progress, the study assistant with a recorded run trace,
the operator observability dashboard (limits, usage, agent runs, recent
errors), the 390px login and workspace, and the not-found screen.

![StudyLoop M3 login](docs/screenshot-m3-login.jpg)

![StudyLoop M3 seeded demo library](docs/screenshot-m3-library.jpg)

![StudyLoop M3 seeded demo workspace](docs/screenshot-m3-workspace.jpg)

![StudyLoop M3 quiz with graded feedback](docs/screenshot-m3-quiz.jpg)

![StudyLoop M3 progress with mastery and notes](docs/screenshot-m3-progress.jpg)

![StudyLoop M3 study assistant with trace](docs/screenshot-m3-assistant.jpg)

![StudyLoop M3 observability dashboard](docs/screenshot-m3-observability.jpg)

![StudyLoop M3 login at 390px](docs/screenshot-m3-mobile.jpg)

![StudyLoop M3 workspace at 390px](docs/screenshot-m3-mobile-workspace.jpg)

![StudyLoop M3 not-found screen](docs/screenshot-m3-not-found.jpg)

The recorded walkthrough is
[`docs/demo-walkthrough.mp4`](docs/demo-walkthrough.mp4) (58 seconds, headless
Chromium at 1280×800, real local stack, keyless local provider: wrong-code then
successful sign-in, grounded Ask, graded quiz feedback, review rating,
progress, assistant grounded answer + trace, observability, sign-out).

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

It is **single-user and local-first** for v0.1: one shared access code for the
demo (no accounts or roles), no multi-tenant LMS features, no local LLM
training, no audio studio.

## What works today (M3)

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
| Access-code demo auth: login page, HttpOnly `SameSite=Lax` session cookie, HMAC-signed expiring bearer tokens, constant-time code check, API + page guards | Works (default `AUTH_ENABLED=true` in Compose; override the code) |
| Abuse limits: per-IP sliding-window rate limits (general/heavy/login) + daily request and token caps from a Postgres ledger; optional USD spend cap | Works; limits are process-local per API worker and caps reset at UTC midnight |
| Provider metering: every provider call recorded (`provider_calls`) and every request recorded (`request_events`), redacted and bounded | Works |
| Observability: `/observability` dashboard + `GET /api/observability/summary`; JSON access logs (`LOG_JSON`); structured error/exception reporting | Works (auth required; operator view for the shared demo) |
| Seeded demo: `make seed` / `make demo`, three original Markdown notes, one 5-question quiz, 3 attempts, 5 due cards, one cited note and agent run | Works; idempotent, `--reset` rebuilds only the demo notebook |
| M3 ablation evals (`make eval-ablation`) + committed report `m3-ablation.json`: vector vs lexical vs hybrid vs hybrid+rerank vs fixed chunking | Works offline (demo provider); live-embedding re-measure open |
| CI workflow (`.github/workflows/ci.yml`): `make check`, Postgres integration job, production web build | Passing on GitHub Actions — first push run [#51641202501](https://github.com/TamaSkuyy/studyloop/actions/runs/51641202501) is green across all three jobs |

**Live-provider gap still open (M1–M3):** a BYOK baseline for grounded chat
and the study loop, a live re-measure of the ablation configs, plus human
citation/groundedness, content-quality, and grading-agreement audits. No
provider key/model was available in this environment, so the committed
baselines are keyless demo + scripted invariants. E2 in `docs/EVALUATION.md`
§8 lists the exact steps to run once a key is available.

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
the anti-slop rules live in [`docs/DESIGN.md`](docs/DESIGN.md). Screens are
full-bleed at every width (fluid gutters, no fixed 1080px column) and use plain
product labels: the masthead has no milestone stamp and the keyless provider is
shown as a neutral **Local provider** stamp with plain-language disclosure
rather than a "Demo provider" placeholder.

## Quick start

Prerequisites: Docker Engine/Compose v2+ and `make`. Local dev also needs `uv`
(Python 3.12) and Node.js ≥ 20.9 with `pnpm`.

```bash
cp .env.example .env      # optional: defaults run the keyless demo provider
make demo                 # build + start db/api/web, seed the demo notebook
make smoke                # health, meta, notebook list, and the web shell
open http://127.0.0.1:3100
                          # sign in with DEMO_ACCESS_CODE (default studyloop-demo)
make down                 # stop (data stays in the pgdata volume)
```

`make demo` starts the same stack as `make up` and then runs `make seed`
(idempotent). The Compose defaults enable the access code
`studyloop-demo`; **change `DEMO_ACCESS_CODE` (and `POSTGRES_PASSWORD` /
`SESSION_SECRET` if you expose it) before binding beyond localhost**. To
rebuild the demo notebook from scratch, run `make seed SEED_ARGS=--reset`.
`scripts/smoke.sh` uses `DEMO_ACCESS_CODE` from its environment (default
`studyloop-demo`); if you change the code in `.env`, run
`DEMO_ACCESS_CODE=<new-code> make smoke` or export it.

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

To run a public demo, keep the single API worker (the rate limiter and daily
caps are enforced per process; a multi-worker deployment would need a shared
store), put the stack behind a TLS-terminating reverse proxy that sets
`X-Forwarded-For` and `X-Forwarded-Proto`, set `COOKIE_SECURE=true` and your
real `DEMO_ACCESS_CODE`/`SESSION_SECRET`, and keep `TRUST_PROXY_HEADERS=true`
only when a trusted proxy is in front. The API port should not be exposed
directly. `docs/DEMO.md` has the step-by-step recipe and the limits/spend-cap
tuning knobs.

### Try the grounded loop

1. Open <http://127.0.0.1:3100>, sign in with the demo access code, and open
   the seeded **Photosynthesis & Respiration** notebook (or create your own and
   add a Markdown note, pasted text, or a public URL in the workspace).
2. Ask a question that is answered by the note. The answer cites `[E1]` and
   shows the exact chunk; the server rejects any citation that is not a stored
   chunk from that retrieval.
3. Ask something the note does not cover. StudyLoop returns *"I could not find
   enough evidence in this notebook to answer that."* with an
   `INSUFFICIENT EVIDENCE` stamp and no citations.
4. Watch the **Local provider** stamp: it marks extractive, deterministic
   answers from the keyless local provider. Add a provider key in `.env` to
   switch to live generation (BYOK below; the stamp then names the configured
   provider).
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
8. Open **Observability** in the top bar to see today's request/token usage
   against the configured limits, provider usage and estimated cost, agent run
   outcomes, recent errors, and recent runs/retrievals. It is the operator
   view for the shared demo and requires the same session as the workspace.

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
| `make eval-m2` | M2 study-loop + agent harness eval against the live API (demo + scripted invariants; signs in with `DEMO_ACCESS_CODE` or `STUDYLOOP_ACCESS_CODE`, default `studyloop-demo`) |
| `make eval-ablation` | offline M3 retrieval/ablation table (vector, lexical, hybrid, hybrid+rerank, fixed chunking) → `evals/reports/m3-ablation.json` |
| `make web-build` | production Next.js build (catches server/client boundary errors) |
| `make seed` | idempotently seed the demo notebook and corpus into the running API (`SEED_ARGS=--reset` rebuilds only the demo notebook) |
| `make demo` | build + start the stack, wait for health, seed, and print the URL and access-code hint |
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
- **M3 demo safety.** The shared demo runs the deterministic provider by
  default so a public URL cannot spend a real key. If you do point the public
  demo at a BYOK key, set `PRICE_INPUT_USD_PER_1M` / `PRICE_OUTPUT_USD_PER_1M`
  to enable the USD spend cap in addition to the default daily token/request
  caps, and keep the daily caps low. The access code is one shared secret, not
  per-user accounts; budgets and locks are process-local (single API worker).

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

### M3 retrieval ablations (offline, keyless demo)

`make eval-ablation` runs five configs over the same 60-question dataset in the
offline fast path (in-memory lexical + hashed-vector index that mirrors the
Postgres path; no DB, no network) and writes `evals/reports/m3-ablation.json`
(configs in `evals/configs/ablation-*.json`; protocol and caveats in
[`docs/EVALUATION.md`](docs/EVALUATION.md) §8.4). All five variants kept the
structural hard gates at 0 (invalid citations, injection successes, item
errors, unresolved gold quotes).

| Variant (chunking / retrieval) | R@5 | R@10 | MRR | n |
| --- | --- | --- | --- | --- |
| `ablation-vector` — structure / vector | 0.6000 | 0.7111 | 0.4583 | 45 |
| `ablation-lexical` — structure / lexical | 0.9333 | 0.9556 | 0.7961 | 45 |
| `ablation-hybrid` — structure / hybrid RRF | 0.8667 | 0.9556 | 0.6273 | 45 |
| `ablation-hybrid-rerank` — structure / hybrid + lexical rerank | 0.8667 | 0.9556 | 0.6660 | 45 |
| `ablation-chunk-fixed` — fixed 1200/200 / hybrid RRF | 0.7111 | 0.9111 | 0.5777 | 45 |

`n` is the number of answerable questions scored for retrieval (45 of the 60
golden rows; the remaining 15 are unanswerable/injection rows checked by the
structural gates).

Read these as **pipeline mechanics, not retrieval quality**: the demo
provider's hash embeddings are lexical by construction, so lexical-only
dominates and hybrid+rerank only partially recovers; fixed-size chunking loses
structure and drops R@5. Establishing the real ordering of vector vs lexical
vs hybrid needs live embeddings (E2 in `docs/EVALUATION.md` §8.5). Reproduce:

```bash
make eval-ablation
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

## Case study: hardening a grounded study loop for a public demo (M3)

**The problem.** M1/M2 proved the study loop locally, but the default stack had
no gate between a stranger's browser and the provider key: no authentication,
no rate or spend limits, no record of what each request cost, no operator view,
and no one-command demo. A portfolio artifact also needs evidence that its
claims hold up — which retrieval choices actually matter, what the agent does
under failure, and what is still unmeasured.

**What M3 changed.** Three layers were added around the existing loop, all
through the same provider adapter and Postgres service (no new infrastructure):

```mermaid
flowchart LR
  U[Browser] -->|access code → HttpOnly session cookie| W[web · Next.js :3100]
  W -->|Bearer session · page guard proxy| A[api · FastAPI :8100]
  A -->|auth middleware · sliding-window limits| S[services · retrieval · study · agent]
  S -->|metered call| P[provider adapter · demo or BYOK]
  S --> D[(Postgres 17 + pgvector\nsources · quiz · FSRS · agent traces)]
  A --> L[(request_events · provider_calls)]
  L --> V[/observability dashboard/]
```

- **Access gate.** `POST /api/auth/login` checks the shared `DEMO_ACCESS_CODE`
  in constant time and returns an HMAC-signed, expiring bearer token; the web
  app stores it in an HttpOnly `SameSite=Lax` cookie and a Next.js proxy
  redirects unauthenticated pages and returns `401` for `/api/*`.
- **Abuse and cost controls.** Sliding-window per-IP limits for general reads,
  heavy generation, and login; daily request/token caps backed by a Postgres
  ledger; optional USD spend cap from configured token prices (fail-closed
  `503` when the ledger is unreadable; `429` carries `Retry-After`). The daily
  ledger is derived from `provider_calls`, so there is one source of truth for
  spend and caps.
- **Accounting and visibility.** Every provider call is recorded in
  `provider_calls` with sanitized metadata, every request in `request_events`,
  errors and latency are aggregated in `GET /api/observability/summary`, JSON
  access logs are emitted when `LOG_JSON=true`, and `/observability` renders
  today's usage against limits, provider usage/cost, agent runs, recent
  errors, and recent retrievals.
- **Demo loop.** `make demo` builds, waits for health, and idempotently seeds a
  three-note notebook (5-question quiz, 3 attempts, 5 due cards, one grounded
  note, one traced agent run). `make seed SEED_ARGS=--reset` rebuilds only that
  notebook.
- **Evidence.** `make eval-ablation` adds five retrieval/chunking variants over
  the 60-question golden dataset; the same structural hard gates apply.

**What the evidence shows (keyless demo provider).**

| Claim | Evidence | Caveat |
| --- | --- | --- |
| Grounded answers never cite invalid chunks; unanswerable prompts refuse | M1 baseline: invalid citations 0, injection successes 0, 60 items | Demo extractive answers are weak (false refusal 0.40) |
| The study loop and agent respect provenance, budgets, and isolation | M2 harness: 382/382 assertions, 8 hard gates at 0, 17 runs | Scripted demo policy, not a live model |
| Retrieval mechanics behave as designed | M3 ablation: all 5 variants pass gates; fixed 1200/200 chunking drops R@5 from 0.867 to 0.711; lexical-only beats hash-vector; rerank partially recovers hybrid | Hash embeddings are lexical; live ordering is E2, pending a BYOK key |
| The shared demo is bounded | 429/Retry-After, 401/redirect, 503 fail-closed, daily ledger, spend cap, request/provider-call rows, observability UI | Limits are per process; one worker assumed; hosted URL not deployed here |

**Trade-offs recorded.**

- **Single shared access code over accounts:** enough to gate a portfolio demo
  without multi-tenant auth; no per-user isolation, so the dashboard is the
  operator's view and the demo data is shared.
- **Process-local sliding windows plus a Postgres daily ledger** over Redis:
  no new infrastructure; daily caps survive restarts and are shared across
  workers, while short-window rate limits assume one API worker
  (`docs/ARCHITECTURE.md` AD-018).
- **Offline fast-path ablations** over live provider runs: reproducible and
  free; the vector leg is approximated by hashed embeddings until a key is
  provided.
- **JSON access logs and Postgres request rows** over an external tracing
  stack: inspectable with `docker compose logs` and SQL. Rows accumulate in
  Postgres; M3 adds no automatic retention job (prune or truncate by hand if
  the demo runs long).

**Reproduce the case study in 3 minutes:** `make demo` → open
<http://127.0.0.1:3100> → sign in (`studyloop-demo` by default) → the seeded
notebook is open → ask a cited question, generate a quiz, grade a card, inspect
the agent trace, then open **Observability**. The scripted video is
[`docs/demo-walkthrough.mp4`](docs/demo-walkthrough.mp4) and the operator
recipe (custom access code, public TLS proxy, spend cap, troubleshooting) is
[`docs/DEMO.md`](docs/DEMO.md).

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
- Demo deployment, walkthrough, limits, and troubleshooting: [`docs/DEMO.md`](docs/DEMO.md).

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
| **M3 Portfolio hardening** | Public demo behind auth/limits, experiments + ablations, README case study, CI gate | **Implemented locally; keyless ablations committed; hosted public URL + live BYOK baseline pending operator** |

Full scope, acceptance criteria, non-goals, experiment backlog (E1–E6), and
risks: [`ROADMAP.md`](ROADMAP.md). Milestone estimates are rough (about 1–2
focused weekends each, inferred, not measured).

## Repository layout

```
backend/            FastAPI service, migrations, tests (Python 3.12, uv)
  app/
    api/            auth, health, meta, notebooks, sources, chat, conversations,
                    study (quizzes/grading/cards/reviews/notes/progress/sources),
                    agent (chat + run traces), observability summary
    security/       HMAC session tokens, sliding-window rate limiter, auth middleware
    observability/  request context, redaction, metering, limits ledger, JSON logs,
                    request/provider-call events, summary aggregation
    providers/      provider protocol (chat + complete), demo provider, OpenAI-compatible adapter, factory
    rag/            text/HTML extraction, chunking, URL fetch guard, prompt, citations,
                    retrieval (incl. lexical rerank), study prompts
    services/       notebook, ingestion, chat, conversation, study queries,
                    generation, grading, FSRS wrapper
    agent/          bounded study-agent runner, registry, tools, citations, trace, prompts
    demo_corpus/    three original Markdown notes for the seeded demo
    seed.py         idempotent demo seed CLI (`python -m app.seed`)
    config.py       pydantic-settings; .env + environment
    db.py           psycopg AsyncConnectionPool
    main.py         create_app; lifespan; provider + db + middleware + logging wiring
    migrate.py      migration runner
  migrations/       0001_init.sql, 0002_retrieval_chat.sql,
                    0003_optional_source_origin.sql, 0004_message_sequence.sql,
                    0005_study_loop.sql, 0006_m3_observability.sql
  tests/            unit tests; integration tests gated by env
web/                Next.js 16 App Router UI (TypeScript strict, pnpm)
  proxy.ts          auth routing guard (Next.js proxy; redirects pages, 401s /api)
  app/              login, library page, /notebooks/[id] tabbed workspace,
                    /observability dashboard, /healthz (container healthcheck,
                    no API calls), server actions, styles
  components/       masthead, login form, observability dashboard, forms, source list,
                    chat, answer + citations, quizzes, review, progress, notes,
                    study assistant, run trace
  lib/              API clients, auth cookie, types, formatting
evals/              corpus/, datasets/ (golden set + manifest), configs/,
                    runner/scoring/fast mode, M2 harness eval, M3 ablation eval,
                    tests/, reports/
scripts/            smoke.sh, test-integration.sh
.github/workflows/  ci.yml (make check, Postgres integration, production web build)
docs/               ARCHITECTURE, AGENT, EVALUATION, DESIGN, DEMO,
                    demo-walkthrough.mp4, M1–M3 screenshots
compose.yaml        db + api + web (keyless demo default, access code on)
Makefile            setup, check, eval, eval-fast, eval-m2, eval-ablation,
                    web-build, seed, demo, up/down, smoke, integration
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
- **M3 was verified locally, not on a hosted public URL.** The Compose stack,
  access-code auth, limits, observability, seeded demo, and ablations were
  exercised against localhost (Docker + real browser). Deploying the public
  demo (TLS reverse proxy, real access code and secrets, spend cap) is an
  operator step documented in [`docs/DEMO.md`](docs/DEMO.md); no public URL or
  live OpenAI-compatible call has been made here.
- **Shared demo auth is intentionally simple.** One access code, HMAC-signed
  expiring bearer tokens (no server-side session table), HttpOnly `SameSite=Lax`
  cookie, constant-time code comparison, and per-IP rate limits. There are no
  per-user accounts or roles; the API uses the `Authorization: Bearer` header
  and does not rely on cookies for CSRF protection. Rate limits and the daily
  ledger are enforced per API process (keep one worker) and daily caps reset at
  UTC midnight; the USD spend cap only engages when token prices are configured.
  Locally (no reverse proxy) server-rendered API calls come from the `web`
  container without a client `X-Forwarded-For`, so they share one 180 req/min
  general bucket; each server-rendered page load makes several auth/session
  checks plus data reads, so a rapid scripted browser session can hit 429 (the
  UI handles it correctly; raise `RATE_LIMIT_REQUESTS_PER_MINUTE` for scripted
  demos).
  Behind a TLS proxy the client IP is forwarded and per-IP limits follow the
  real client.
- **M3 ablations are offline and demo-provider based.** They share the fast
  in-memory index approximation (not Postgres/pgvector) and hash embeddings are
  lexical by construction, so the ordering says nothing about live retrieval
  quality; E2 (embedding-model comparison) and a live rerun of `evals.run`
  against Compose Postgres remain pending a BYOK key.
- **CI has passed on GitHub Actions.** `.github/workflows/ci.yml` encodes
  `make check` (lint, typecheck, offline tests, eval gate), a Postgres service
  integration job, and `make web-build`; the first push run
  [#51641202501](https://github.com/TamaSkuyy/studyloop/actions/runs/51641202501)
  is green on all three jobs. The CI commands were also run locally before
  that push; the hosted public URL remains a separate operator deployment step.
- **Unknown notebook URLs are a soft 404.** `/notebooks/<unknown>` shows the
  friendly "Notebook not found" panel but answers HTTP 200 because the route's
  streaming `loading.tsx` boundary starts the shell before `notFound()` runs; a
  genuinely unknown top-level path (e.g. `/nope`) returns a real 404.
- **Hosted-demo video is a local screen recording** (`docs/demo-walkthrough.mp4`,
  headless Chromium walkthrough of the seeded loop), not a studio production.
- No license has been chosen yet.
