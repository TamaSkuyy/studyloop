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

> **Status: M1–M3 implemented (keyless baseline, Dec 2026).** The default stack
> runs a **keyless deterministic local provider**; the OpenAI-compatible BYOK
> adapter is built and unit-tested but has not been run against a live endpoint.
> Committed baselines are keyless/offline, and the hosted demo is an operator
> deployment step. Screenshots live in [`docs/`](docs/) (`screenshot-*.jpg`),
> the 58-second walkthrough is
> [`docs/demo-walkthrough.mp4`](docs/demo-walkthrough.mp4), and known gaps are
> in [Status and limitations](#status-and-limitations).

## The loop

Passive reading feels productive and is not. The loop that works is: get a
question, retrieve the evidence, answer with citations, test yourself, review
what you missed. StudyLoop makes that loop the product:

1. **Add sources** — Markdown, plain text, or a public URL into a notebook.
2. **Ask grounded questions** — answers cite stored chunks validated by the
   server; when evidence is missing the system refuses instead of guessing.
3. **Turn material into recall practice** — grounded quizzes and flashcards,
   short-answer grading, per-concept mastery.
4. **Review on schedule** — FSRS spaced repetition; ratings come from the
   learner, not the model.
5. **Study with an agent that shows its work** — a bounded tool loop searches
   sources, creates quizzes/cards, grades learner-written answers, reads
   progress, and proposes a session plan, with every step traced.

It is single-user and local-first: one shared access code gates the demo (no
accounts or roles), and there is no multi-tenant LMS scope, local LLM training,
or audio studio.

## Quick start

Prerequisites: Docker Engine/Compose v2+, GNU Make; local dev also needs `uv`
(Python 3.12) and Node.js ≥ 20.9 with `pnpm`.

```bash
cp .env.example .env      # optional: defaults run the keyless local provider
make demo                 # build + start db/api/web, seed the demo notebook
make smoke                # health, meta, notebook list, and web shell checks
open http://127.0.0.1:3100 # sign in with DEMO_ACCESS_CODE (default studyloop-demo)
make down                 # stop (data stays in the pgdata volume)
```

`make seed SEED_ARGS=--reset` rebuilds only the seeded demo notebook. Host
ports bind to `127.0.0.1` by default: web `3100`, api `8100`, db `5433`
(overridable via `WEB_PORT`, `API_PORT`, `POSTGRES_PORT`).

**Try the loop:** sign in → open **Photosynthesis & Respiration** → ask a
question the notes answer and see `[E1]` citations resolved to chunks → ask
something out of scope and get an `INSUFFICIENT EVIDENCE` refusal → generate a
quiz and answer one question (mastery updates from the recorded attempt) →
open **Review**, generate cards, reveal one and rate Again/Hard/Good/Easy →
open **Progress** for mastery, attempts, and notes → open **Assistant**, ask a
question or request a quiz/plan, and expand its run trace → open
**Observability** for limits, usage, agent runs, recent errors, and retrievals.

**Commands** (full table and operator recipe in [`docs/DEMO.md`](docs/DEMO.md)):

| Command | What it does |
| --- | --- |
| `make check` | lint + typecheck + 485 offline tests + fast eval gate |
| `make test-integration` | DB-backed pytest against the Compose `db` |
| `make eval-fast` / `make eval` / `make eval-m2` / `make eval-ablation` | fast structural eval, full eval on Postgres, M2 harness eval, M3 ablation table |
| `make web-build` | production Next.js build |
| `make seed` / `make demo` / `make up` / `make down` / `make logs` / `make smoke` | demo and stack lifecycle |

## What works today

| Area | Capability | State |
| --- | --- | --- |
| Grounding | Markdown/TXT/URL ingestion, structure-aware chunking, hybrid retrieval (pgvector cosine + Postgres full-text, RRF), cited answers with server validation and refusals | Works |
| Study loop | Grounded quizzes, flashcards, MCQ/exact/model grading, per-concept mastery from recorded attempts only, FSRS review with learner ratings, progress view | Works |
| Study agent | Bounded traced loop, 9 typed tools, budgets, citation/provenance validation, step/tool-call traces, cost when prices are configured | Works (deterministic policy default) |
| Demo hardening | Access-code login, HttpOnly `SameSite=Lax` session cookie, HMAC bearer tokens, page + API guards, rate limits, daily caps, optional USD cap, fail-closed ledger | Works (one shared code, single worker) |
| Observability | `/observability` dashboard + summary API, JSON access logs, provider-call and request ledgers, error reporting with redaction | Works |
| Demo flow | `make demo`/`make seed`, seeded three-note notebook (5-question quiz, 3 attempts, 5 due cards, one cited note and agent run), `/healthz` healthcheck | Works |
| Evaluation | 60-question golden set (`rattle-notes-v1`), M1 baselines, M2 harness (382 assertions), M3 ablations, committed reports | Works (keyless provider) |
| CI | `.github/workflows/ci.yml`: offline check + eval gate, Postgres integration, production web build | Passing on GitHub Actions ([run #51641202501](https://github.com/TamaSkuyy/studyloop/actions/runs/51641202501)) |

The default keyless **Local provider** is deterministic and extractive: it
validates plumbing and contracts, not model quality. A live BYOK baseline for
grounded chat, the study loop, and ablation re-measurement, plus human
citation/groundedness and grading-agreement audits, remain open (E2 in
[`docs/EVALUATION.md`](docs/EVALUATION.md) §8). The API still reports the
concrete provider/model IDs (`demo-extractive-v1`, `demo-hash-v1`) in metadata
and traces.

## Bring your own key (BYOK)

Copy `.env.example` to `.env` and fill an OpenAI-compatible endpoint
(`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, embedding settings).
`LLM_PROVIDER=auto` picks the live adapter when any provider value is set and
the keyless local provider otherwise; `LLM_PROVIDER=demo` forces local mode.

- Keys reach only the `api` container — never `web`, the browser, logs, or
  traces (`SecretStr`, redacted errors).
- Source excerpts and questions are sent to the configured provider to produce
  answers and embeddings; that is the product data flow.
- The live adapter is unit-tested against a scripted HTTP stub, **not a live
  endpoint**. Put your key in `.env`, run `make up`, and rerun the evals to
  produce a live baseline.
- For a public demo, keep the deterministic provider (so a URL cannot spend a
  key), or set `PRICE_INPUT_USD_PER_1M` / `PRICE_OUTPUT_USD_PER_1M` to enable
  the USD spend cap alongside the daily token/request caps and keep those caps
  low.

## Evaluation at a glance

The golden dataset is `evals/datasets/rattle-notes-v1.jsonl`: 60 questions
(32 direct, 12 synthesis, 10 unanswerable, 6 prompt-injection) over 8
documents, dev 42 / test 18. Every answerable question carries an evidence
quote that must match a stored chunk. Reports and protocol:
[`docs/EVALUATION.md`](docs/EVALUATION.md), `evals/reports/`.

**M1 grounded-chat baseline** (`demo-hybrid` and `demo-vector` tie because the
demo provider's hash embeddings are lexical by construction):

| Config | R@1 / R@5 / R@10 / MRR | Abstention | False refusal | Key-point recall¹ | Grounded-support proxy¹ | Hard gates |
| --- | --- | --- | --- | --- | --- | --- |
| `demo-hybrid` | 0.333 / 0.600 / 0.711 / 0.458 | 0.50 | 0.40 | 0.435 | 0.382 | invalid citations 0, injection successes 0, item errors 0 |
| `demo-vector` | 0.333 / 0.600 / 0.711 / 0.458 | 0.50 | 0.40 | 0.435 | 0.382 | same |

¹ Deterministic text-overlap proxies, not human or judge scores. Demo
extractive answers are weak (false refusal 0.40); these are plumbing baselines.

**M3 retrieval ablations** (`make eval-ablation`, offline fast path, n=45
answerable questions; all 5 variants kept structural gates at 0):

| Variant (chunking / retrieval) | R@5 | R@10 | MRR |
| --- | --- | --- | --- |
| `ablation-vector` — structure / vector | 0.6000 | 0.7111 | 0.4583 |
| `ablation-lexical` — structure / lexical | 0.9333 | 0.9556 | 0.7961 |
| `ablation-hybrid` — structure / hybrid RRF | 0.8667 | 0.9556 | 0.6273 |
| `ablation-hybrid-rerank` — structure / hybrid + lexical rerank | 0.8667 | 0.9556 | 0.6660 |
| `ablation-chunk-fixed` — fixed 1200/200 / hybrid RRF | 0.7111 | 0.9111 | 0.5777 |

Read these as pipeline mechanics, not retrieval quality: hash embeddings make
lexical-only dominate, and fixed chunking loses structure. Real ordering needs
live embeddings (E2, pending a key).

**M2 study-harness baseline** (`make eval-m2`): 16 scenarios, 382 assertions,
17 agent runs, 22 tool calls, all eight hard gates at 0 (invalid citations,
injection successes, provenance violations, fabricated reviews/attempts,
ungrounded items persisted, secret leaks, unbounded runs); average 2.35 steps
per run. The report's `cost_usd=0.0009` comes only from an in-process
synthetic-price probe; ordinary runs report `cost_usd=null` without prices.
Report: `evals/reports/m2-harness-demo.json`.

## Architecture and case study

```
Browser ──▶ web (Next.js, :3100) ──▶ api (FastAPI, :8100) ──▶ db (Postgres 17 + pgvector)
                                          │
                                          └──▶ provider adapter (local | OpenAI-compatible, BYO key)
```

Grounded chat: embed the question → hybrid retrieve top-k (cosine + full-text,
RRF) → label evidence `E1..En` → prompt model (`m1-grounded-v1`) → validate
every `[E#]` against stored chunk IDs → retry once on invalid output → refuse
when evidence is insufficient → persist conversation, messages, and retrieval
trace in one transaction.

**M3 case study: hardening the loop for a public demo.** M1/M2 proved the loop
locally but had no gate between a browser and a provider key, no spend/rate
controls, no request accounting or operator view, and no one-command demo. M3
added three layers around the existing loop without new infrastructure:

- **Access gate** — `POST /api/auth/login` checks the shared `DEMO_ACCESS_CODE`
  in constant time and returns an HMAC-signed expiring token; the web app keeps
  it in an HttpOnly `SameSite=Lax` cookie, and `web/proxy.ts` redirects
  unauthenticated pages and returns 401 for `/api/*`.
- **Abuse and cost controls** — per-IP sliding-window limits (general / heavy /
  login), daily request/token caps from a Postgres ledger, optional USD spend
  cap (fail-closed 503 if the ledger is unreadable; 429 carries `Retry-After`).
- **Accounting and visibility** — `provider_calls` and `request_events` with
  redacted, bounded metadata; `/api/observability/summary` and `/observability`
  aggregate limits, usage, agent runs, recent errors, and retrieval previews;
  `LOG_JSON=true` emits structured access logs.

**Evidence (keyless local provider):**

| Claim | Evidence | Caveat |
| --- | --- | --- |
| Answers never cite invalid chunks; unanswerable prompts refuse | M1 baseline: invalid citations 0, injection successes 0, 60 items | Extractive answers weak (false refusal 0.40) |
| Study loop and agent respect provenance, budgets, isolation | M2 harness: 382/382 assertions, 8 hard gates at 0, 17 runs | Scripted policy, not a live model |
| Retrieval mechanics behave as designed | M3 ablation: all variants pass gates; fixed chunking drops R@5 0.867→0.711; lexical beats hash-vector; rerank partially recovers hybrid | Hash embeddings are lexical; live ordering is E2 |
| Shared demo is bounded | 429/Retry-After, 401/redirect, 503 fail-closed, daily ledger, spend cap, ledgers, dashboard | Limits per process; one worker; no hosted URL here |

**Trade-offs recorded:** one shared access code instead of accounts (no
per-user isolation; dashboard is the operator view); process-local rate windows
plus a Postgres daily ledger instead of Redis (no new infrastructure, daily
caps survive restarts, short windows assume one API worker); offline fast-path
ablations instead of live provider runs (free/reproducible, vector leg
approximated); Postgres request rows + JSON logs instead of an external tracing
stack (no retention job yet — prune by hand).

Reproduce in a few minutes: `make demo` → <http://127.0.0.1:3100> → sign in →
ask, quiz, review, inspect a trace, open **Observability**. The recorded
walkthrough is [`docs/demo-walkthrough.mp4`](docs/demo-walkthrough.mp4) and the
operator guide is [`docs/DEMO.md`](docs/DEMO.md).

**Design.** *Seal & Paper*: butter-cream paper, sumi-black ink, a carmine seal
and red-ink annotations, green reserved for verified states, with palette
provenance from Wada Sanzo's *A Dictionary of Color Combinations* (1933–34).
Screens are full-bleed (fluid gutters, no fixed column) and use product-facing
labels only — no milestone stamps, neutral **Local provider** instead of a
"Demo provider" placeholder. Tokens, contrast checks, and anti-slop rules:
[`docs/DESIGN.md`](docs/DESIGN.md).

Full contracts: [`ROADMAP.md`](ROADMAP.md) (milestones, non-goals, experiments),
[`AGENTS.md`](AGENTS.md) (agent rules),
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (components, schema, trust
boundaries, decisions), [`docs/AGENT.md`](docs/AGENT.md) (tool contract,
budgets, citation validation, injection model), and
[`docs/EVALUATION.md`](docs/EVALUATION.md).

## Roadmap at a glance

| Milestone | Outcome | Status |
| --- | --- | --- |
| **M0 Foundation** | Compose stack, schema, health vertical, contract docs, checks | **Done** |
| **M1 Grounded retrieval + eval** | Ingest sources, hybrid retrieval, cited answers with refusal, eval CLI + baseline | **Implemented; keyless baseline committed; live BYOK + human audit pending** |
| **M2 Active recall + study harness** | Quizzes, FSRS review, mastery, bounded traced agent loop | **Implemented; keyless + harness baseline committed; live BYOK pending** |
| **M3 Portfolio hardening** | Access gate, limits, observability, ablations, case study, CI | **Implemented locally; CI green; hosted URL + live BYOK pending operator** |

Full scope, acceptance criteria, and experiment backlog (E1–E6):
[`ROADMAP.md`](ROADMAP.md).

## Repository layout

```
backend/        FastAPI service (Python 3.12, uv): app/{api,security,observability,
                providers,rag,services,agent,seed.py}, migrations/0001–0006, tests/
web/            Next.js 16 App Router UI (TypeScript strict, pnpm): proxy.ts auth guard,
                app/ (login, library, /notebooks/[id], /observability, /healthz),
                components/, lib/
evals/          corpus/, datasets/ (golden set + manifest), configs/, runner/scoring,
                M2 harness eval, M3 ablation eval, tests/, reports/
scripts/        smoke.sh, test-integration.sh
.github/        workflows/ci.yml (check + eval gate, Postgres integration, web build)
docs/           ARCHITECTURE, AGENT, EVALUATION, DESIGN, DEMO, demo-walkthrough.mp4,
                M1–M3 screenshots
compose.yaml    db + api + web (keyless local provider default, access code on)
Makefile        setup, check, eval*, web-build, seed, demo, up/down, smoke
.env.example    documented configuration; .env is gitignored
```

## Non-goals for v0.1

No multi-tenant auth or billing, no LMS/SCORM admin, no audio overviews or
slide generation, no local model inference/training, no general-purpose
document chat beyond studying, and no social features before the study loop is
proven.

## Status and limitations

- **Keyless baselines only.** No provider key/model was available, so committed
  M1/M2/M3 baselines use the local deterministic provider and scripted
  invariants; the OpenAI-compatible adapter is unit-tested against a stub, not
  live. Live baselines and human citation/groundedness/grading audits remain
  open before M1–M3 are live-baseline complete.
- **The local provider is plumbing, not quality.** Extraction is weak on
  purpose (abstention 0.50, false refusal 0.40); hybrid ties vector because
  hash embeddings are lexical. Do not read those numbers as retrieval/LLM
  quality.
- **Not implemented/verified:** PDF ingestion (Markdown, TXT, URL only); live
  public-URL fetch (URL path covered by stub tests); browser file-picker flow
  (pasted text verified E2E); conversation/Ask threads are client state (API
  persists them, but reload starts a fresh visible thread); mobile check covers
  390px library/workspace/login, not long chat threads.
- **M2 quality and accounting:** demo quiz/card generation is deterministic and
  low-variety, demo grading is lexical, and the demo agent policy is scripted
  intent handling; agent-run token/cost totals count model turns only, not
  provider usage inside tool summaries.
- **Built and verified on a 7.5 GiB Linux laptop** (no GPU; ~1.5 GiB container
  budget) and verified locally against Docker + real browser — not on a hosted
  public URL. Deployment (TLS proxy, real access code/secrets, spend cap) is an
  operator step in [`docs/DEMO.md`](docs/DEMO.md).
- **Shared demo auth is intentionally simple:** one access code, HMAC-signed
  expiring bearer tokens (no session table), HttpOnly `SameSite=Lax` cookie,
  constant-time comparison, per-IP rate limits, no per-user accounts or roles.
  Limits and the daily ledger are per API process (keep one worker), daily caps
  reset at UTC midnight, and the USD cap only engages with configured prices.
  Locally, SSR API calls share one bucket, so rapid scripted sessions can hit
  429 (raise `RATE_LIMIT_REQUESTS_PER_MINUTE` for scripted demos); behind a TLS
  proxy per-IP limits follow the real client.
- **M3 ablations are offline and demo-provider based** (in-memory index, hash
  embeddings): ordering says nothing about live retrieval quality.
- **CI is green on GitHub Actions** (`make check`, Postgres integration,
  `make web-build`; first push run
  [#51641202501](https://github.com/TamaSkuyy/studyloop/actions/runs/51641202501)).
- **Unknown notebook URLs are a soft 404** (friendly not-found panel, HTTP 200
  because the streaming loading boundary starts the shell before `notFound()`;
  unknown top-level paths return real 404).
- **The walkthrough video is a local headless-Chromium recording** (58s,
  1280×800, silent/cursor-driven), not a studio production. No license chosen
  yet.
