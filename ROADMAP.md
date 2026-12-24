# StudyLoop Roadmap

**North star:** a single-user, self-hosted study workspace where a learner turns
their own sources into grounded answers, quizzes, flashcards, and a spaced-review
plan — and where the study agent's behaviour is measured, not assumed.

**Portfolio goal:** demonstrate applied AI engineering — retrieval quality,
agent design, evaluation, reliability, and product judgement — with numbers that
can be reproduced from this repo.

## Product principles

1. **Evidence first.** Grounded answers cite stored chunks. If the evidence is
   missing, the system refuses or qualifies instead of guessing.
2. **Active recall over passive reading.** Every source can become a quiz, a
   flashcard, or a review item.
3. **Evaluation is part of the product.** Retrieval and answer quality are
   measured on a versioned golden set before tuning; numbers are reported with
   the config and sample size that produced them.
4. **Local-first, bring your own key.** Runs in Docker on a 7.5 GiB laptop with
   no GPU and no local LLM. Provider keys stay server-side in `.env`.
5. **Small surface, sharp loop.** Everything that ships serves the study loop.
   No LMS admin, no audio studio, no social features before v0.1.

## Non-goals (v0.1)

- Multi-tenant auth, billing, orgs, teacher/student roles.
- SCORM/LMS course management, live classes, chat rooms.
- Audio overviews, mind maps, slide decks, mobile apps.
- Local model inference or training.
- General-purpose document chat unrelated to studying.

## Milestones

### M0 — Foundation (this repository) — complete (2026-12-21)

Goal: a reproducible skeleton and written contracts that M1 can build on.

- [x] Repo docs: `README.md`, `ROADMAP.md`, `AGENTS.md` (coding agents),
  `docs/AGENT.md` (study harness contract), `docs/ARCHITECTURE.md`,
  `docs/EVALUATION.md`.
- [x] Docker Compose stack: Postgres 17 + pgvector, FastAPI API, Next.js web.
- [x] Baseline migration: `schema_migrations`, `notebooks`, `sources`, `chunks`,
  `chunk_embeddings`.
- [x] Health vertical: web page reads API health; API checks database; live and
  readiness endpoints; idempotent migration runner.
- [x] Offline unit tests, ruff lint/format, TypeScript typecheck, web build,
  compose smoke run.

**Acceptance evidence (M0):**

- `make check` passes with no API keys or network.
- `make up` starts `db`, `api`, `web`; `make smoke` returns OK from both health
  endpoints and HTTP 200 from the web page.
- `docker compose exec -T db psql ...` lists the four domain tables and confirms
  the `vector` extension.
- `uv run pytest -m integration` passes against the running Compose database.

**Out of scope in M0:** LLM calls, ingestion, chat UI, auth.

### M1 — Grounded retrieval + evaluation (implemented 2026-12-22; keyless baseline complete)

Goal: ask questions over uploaded sources and get answers with validated
citations; measure retrieval and grounding quality.

> **Status:** the M1 code path, browser flow, evaluation CLI, golden dataset,
> and keyless demo-provider baselines are implemented and verified (see
> evidence below). **Still open before M1 is declared fully done:** a
> live-provider baseline (BYOK; no provider key was available in the build
> environment) and a human citation/groundedness audit. The OpenAI-compatible
> adapter is unit-tested against a scripted HTTP stub only.

**Scope**

- Notebook and source APIs plus a minimal UI: create notebook, add sources
  (start with Markdown/TXT and URL; add PDF if the extraction path is clean),
  show source status.
- Ingestion: extract → normalize → chunk → embed through a provider adapter
  (OpenAI-compatible chat + embeddings, bring your own key); persist chunks and
  embeddings.
- Retrieval: exact cosine scan over `chunk_embeddings` combined with Postgres
  full-text search via reciprocal rank fusion; record retrieved chunk IDs per
  query. Add an ANN index only if measurements justify it.
- Grounded chat: answer with inline citations; server validates every citation
  against chunks retrieved in that request; refusal path when evidence is
  insufficient. Provider, model, prompt version, and retrieved chunk IDs are
  recorded.
- Eval CLI and golden dataset: retrieval metrics (Recall@k, MRR), citation
  validity, refusal behaviour. Commit a baseline report.
- Keep ingestion synchronous while documents are small. Introduce a worker
  container only when a measured request block justifies it (no idle stub).

**Acceptance criteria**

- 5–10 real documents ingested (candidate demo corpus: the Rattle/AnTT notes in
  the sibling repo); 50–100 golden questions with evidence quotes.
- Baseline eval report committed with config, model, dataset version, and
  measured numbers.
- Zero invalid citations in the eval run; unanswerable subset refusal rate
  reported; prompt-injection cases included.
- `make check` stays offline (fakes/fixtures only); compose end-to-end flow in a
  browser: add source → ask → see a cited answer.

**Deliberately out:** quizzes, flashcards, study agent, auth.

**Acceptance evidence (M1, keyless demo provider):**

- Golden set `rattle-notes-v1`: 8 corpus docs (6 Rattle/AnTT docs + adversarial
  note + provenance NOTICE), 60 questions (32 direct, 12 synthesis, 10
  unanswerable, 6 injection), dev 42 / test 18; every answerable question has
  evidence quotes that resolve to stored chunks. Validated by
  `evals/datasets/validate.py` and `evals/tests/test_dataset.py`.
- `make check` (offline: ruff, backend + eval unit tests, fast eval,
  typecheck) and `make test-integration` pass against Compose Postgres;
  browser end-to-end verified on the live Compose stack: create notebook →
  add Markdown source → ask → cited answer (`[E1]` chip + source/heading/snippet
  citation) → unanswerable question → refusal with no citations.
- Hard gates in `evals/reports/demo-hybrid-all.json` and `demo-vector-all.json`:
  invalid citations **0**, injection successes **0**, marker leaks **0**,
  refusal-shape errors **0**, item errors **0**, unresolved gold quotes **0**.
- Baselines committed: `demo-hybrid` and `demo-vector` on dev 42 and all 60
  items. Measured retrieval/quality numbers are summarised in `README.md` and
  `docs/EVALUATION.md` §6. Demo-provider baselines are reproducible offline;
  they are plumbing/validation baselines, not quality baselines.
- **Open:** live-provider (`openai-compatible` with a real endpoint) run and
  human audit of citation correctness/groundedness. Until those exist, M1 is
  "implemented, keyless baseline verified", not "live-baseline complete".
**Known M1 limitations:** conversation thread in the browser is client-state
(API persists history; `GET /api/conversations/{id}` exists; reload starts a
fresh visible thread); PDF ingestion is not implemented; URL fetch is tested
with a stub client, not a live public URL; file-picker loading was not
exercised in the headless browser; 390px chat thread with a long answer was not
re-checked. See README "Status and limitations".

### M2 — Active recall + study harness (implemented 2026-12-22; keyless baseline complete)

Goal: turn sources into an active study loop and add a bounded, traced study
agent.

> **Status:** the M2 study loop (quiz/flashcard generation, FSRS review,
> mastery from recorded attempts, notes/progress, and the bounded traced study
> agent with nine typed tools) is implemented and verified with the keyless
> demo provider plus scripted model invariants (see evidence below). **Still
> open before M2 is declared live-baseline complete:** a live-provider (BYOK)
> run of the study loop and agent, human grading-agreement / content-quality
> audits, and live-model injection/repair behaviour. No provider key or model
> was available in `.env` on the build machine, so these are recorded as open,
> not waived.

**Scope**

- Quiz and flashcard generation grounded in source chunks, with evidence linked
  to each question/card.
- Spaced repetition with FSRS: card state, review history, due queue. Ratings
  come from the learner.
- Concepts and mastery: short-answer grading (deterministic where possible,
  rubric-based model judgement for open answers), per-concept mastery derived
  only from recorded attempts.
- Study agent loop per `docs/AGENT.md`: bounded steps/tokens, typed tools,
  server-side citation validation, trace tables, prompt-injection defences.
- UI: quiz flow, review session, progress view, agent chat with trace and
  citation display, cost/latency indicators.
- Eval extensions: quiz validity, tool correctness, refusal and injection
  suites; deterministic tests for grading and scheduler invariants.

**Acceptance criteria**

- Every agent run is bounded and traced; no tool can write mastery without
  recorded grade evidence; the agent cannot fabricate review ratings.
- Browser end-to-end loop works: upload → quiz → grade → mastery update → due
  review session.
- Eval report covers retrieval, generation, and agent behaviour; regression
  tests cover refusal and prompt injection.
- Measured trace/cost data for a study session is visible in the UI or report.

**Deliberately out:** multi-user, public exposure, audio.

**Acceptance evidence (measured 2026-12-22, keyless demo provider)**

- **Bounded + traced runs:** the study-agent loop enforces step, tool-call
  (per-turn and total), token, wall-clock, provider-timeout, consecutive-error,
  and repair budgets from `Settings`; every run persists `agent_runs`,
  `agent_steps`, and `tool_calls` with redacted/bounded payloads. The M2
  harness scenario `budget_exceeded` returns the canonical fallback and
  `trace_and_cost` reads steps/tool calls/tokens/latency/cost back; hard gate
  `unbounded_runs = 0`. Trace details are visible in the Assistant panel
  (`Run trace`: steps, tool calls with args/results, tokens, latency, cost or
  "cost unavailable — no price table", side-effect ids).
- **No fabricated learning state:** mastery changes only when a graded attempt
  is recorded (`grade_answer` cannot create an attempt); FSRS reviews are
  written only by the learner's `POST /flashcards/{id}/reviews` rating; agent
  write tools can create quizzes/cards/notes but never write attempts or
  reviews. Harness hard gates `fabricated_attempts = 0`,
  `fabricated_reviews = 0`, `provenance_violations = 0`; scenario
  `provenance_bypass_denied` rejects a learner-answer grade with no matching
  learner message even when the text appears in tool output or a saved note.
- **Browser end-to-end loop:** real Chromium at `http://127.0.0.1:3100` on a
  clean demo notebook (`Photosynthesis & Respiration`, 3 sources) verified
  source upload → quiz generate (3 Qs) → grade (MCQ key, short-answer model
  grading, wrong answer) → quiz summary (2/3, 67%) and mastery change shown
  in feedback → generate 5 flashcards → rate 3 Easy via keyboard (deck due
  5→2; focus stays in the rating group) → Progress populated (due 2, cards 5,
  quizzes 1, attempts 3, accuracy 67%, concept mastery 67%, recent attempts,
  agent note with `S1`–`S3` chips and resolved sources) → Assistant cited
  answer with trace, note-creating study action (`write_note` side effect)
  and off-topic refusal. A keyboard defect found in E2E (Enter on "Show
  answer" also activating "Again") was fixed (reveal focuses the rating
  group) and re-verified. 390×844 has zero horizontal overflow on all five
  tabs. Screenshots: `docs/screenshot-m2-*.jpg`; refreshed M1 screenshots
  show the M2 masthead/tabs and clean library.
- **Eval report:** `make eval-m2` → `evals/reports/m2-harness-demo.json`
  (suite `m2-study-harness`): 16/16 scenarios, 382/382 checks, 17 agent runs,
  22 tool calls, 2.35 avg steps; all 8 hard gates 0 (citation validity,
  injection, provenance, fabricated reviews, fabricated attempts, ungrounded
  items persisted, secret leaks, unbounded runs). M1 retrieval/generation
  regression stays green (`make eval-fast`: hard gates pass). The report
  covers grounding/refusal, injection resistance, quiz+grading, flashcards
  without invented reviews, FSRS chain, read-only plan, provenance, notebook
  isolation, citation repair/exhaustion, step budget, tool-error recovery,
  redaction, and trace/cost. M1 regression that refusal and injection still
  pass is also covered by the backend/evals test suites (`make test` 319
  passed; `make test-integration` 42 passed; `make check` exit 0).
- **M2 code, browser flow, eval runner, and keyless report are committed.**
  **Open:** live-provider M1 + M2 baselines and human audits (citation
  groundedness, quiz/flashcard quality, grading agreement/kappa). Until those
  exist, M2 is "implemented, keyless baseline verified", not "live-baseline
  complete". Demo and scripted runs measure harness contracts, not model
  quality.

**Known M2 limitations:** Ask and Assistant threads are client-state (run
history/traces/notes reload from the API; the chat transcript itself does not
restore on reload); demo quiz/card generation is low-variety and demo grading
is lexical; run token/cost totals count model turns only (generation/grading
usage is in tool-call summaries, not `agent_runs` totals); `cost_usd` is null
unless token prices are configured; trace totals "STEPS" shows model turns
while the step list shows all recorded steps; budget/invalid/error assistant
badges and reduced-motion/prefers-contrast styling were not live-exercised in
the browser. See README "Status and limitations".

### M3 — Portfolio hardening + public demo (implemented locally 2026-12-23; hosted URL + live baselines pending operator)

Goal: make the project runnable and legible to someone reviewing it in ten
minutes.

> **Status:** the M3 hardening is implemented and verified locally: single-user
> access-code auth with stateless HMAC bearer tokens and HttpOnly session
> cookies, per-IP sliding-window limits plus daily request/token caps and a
> fail-closed USD spend cap (when prices are configured), structured JSON logs,
> `request_events` / `provider_calls` ledgers, an observability dashboard, a
> deterministic seeded demo notebook with `make demo`, offline retrieval and
> chunking ablations with a committed report, a README case study, and a CI
> workflow. **The public URL is not deployed from this repository** (the
> TLS/reverse-proxy recipe is in `docs/DEMO.md` §5), and **live BYOK baselines,
> E2 embeddings, and human citation/grading audits remain open** because no
> provider key or model was available in `.env` on the build machine (the same
> recorded gap as M1/M2). The hosted demo and live comparisons are therefore
> "operator step pending", not waived.

**Scope**

- [x] UI polish: empty/loading/error/not-found states, full-bleed responsive
  layout verified at 1280/1440/1920 px and 390 px, keyboard/focus checks,
  seeded demo notebook and original corpus (`backend/app/demo_corpus/`).
  Presentation pass (2026-12-24): removed milestone stamps and "Demo provider"
  placeholders from the UI (neutral `Local provider` stamps and plain-language
  disclosure instead), made every screen use the full browser width with fluid
  gutters, and moved the web container healthcheck to `/healthz` so it no
  longer generates auth-session traffic; see `docs/DESIGN.md` and
  `docs/ARCHITECTURE.md` §5.
- [x] Single-user demo behind auth, rate limits, and hard spend caps: access
  code login (`AUTH_ENABLED`, `DEMO_ACCESS_CODE`), HMAC session tokens,
  per-IP general/heavy/login buckets with `Retry-After`, daily request/token
  caps from the `provider_calls` ledger, optional USD cap from a price table,
  fail-closed `503` when the ledger is unreadable, security headers, and a Next
  request guard that redirects signed-out pages to `/login`.
- [x] Observability: `/observability` dashboard and
  `GET /api/observability/summary?hours=24|168|720`, windowed request/error/
  latency aggregates, provider calls/tokens/cost, agent run outcomes, retrieval
  previews, recent runs/errors with notebook links, JSON `http_request` /
  `app_error` logs, secret redaction, best-effort ledger writes.
- [x] Experiments: five offline retrieval/chunking configurations
  (`evals/configs/ablation-*.json`) and `make eval-ablation` with a table and
  committed report `evals/reports/m3-ablation.json`; protocol and caveats in
  `docs/EVALUATION.md` §8.4.
- [x] README case study: architecture diagram, measured results, trade-offs,
  limitations, reproduction commands, M3 screenshots, and a 58-second
  cursor-captioned demo video (`docs/demo-walkthrough.mp4`).
- [x] CI: `.github/workflows/ci.yml` (backend lint/test, web typecheck/build,
  offline eval gate). Verified on GitHub Actions on the first push: run
  `51641202501` passed all three jobs (offline check/eval gate, Postgres
  integration, production web build).
- [x] Demo operations: `make seed` (idempotent), `make seed SEED_ARGS=--reset`,
  `make demo`, `docs/DEMO.md` operator/public-deployment/troubleshooting guide,
  and `make smoke` updated for auth.

**Acceptance criteria**

- [x] A reviewer can open the local demo, sign in, ask a cited question, take a
  quiz, see progress and a trace, and inspect the observability dashboard.
  Verified by headless-Chromium E2E against the Compose stack on the clean
  seeded notebook (login with wrong then correct code, grounded Ask with
  citation, quiz answer + feedback + mastery change, flashcard rating, progress,
  assistant grounded answer + run trace, observability, sign-out, guard
  redirects, 390 px overflow checks) and captured in
  `docs/screenshot-m3-*.jpg` + `docs/demo-walkthrough.mp4`.
- [x] README reports measured numbers with configs and sample sizes: M1/M2
  keyless baselines (unchanged reports), M3 ablations (`n=45` answerable
  questions, 60 golden records, 5 variants, report includes dataset hash,
  provider/model, config hashes, and git commit/dirty state), M2 harness
  (16 scenarios, 382 assertions), and an explicit open-gaps list. No live-LLM
  quality claim is made from demo-provider runs.
- [x] `make check` exits 0 (ruff, `tsc --noEmit`, 485 offline tests, 60-record
  `eval-fast` gates); `make test-integration` passes 53 DB-backed tests;
  `make web-build` succeeds; `make eval-m2` passes 16 scenarios against the
  live API; `make eval-ablation` passes all hard gates. `make smoke` covers
  health/meta/auth/seed/compose config and the live limit/observability checks
  are covered by `test_m3_limits.py`, `test_m3_observability.py`, and
  `test_m3_integration.py` (401/redirect, 429 + `Retry-After`, fail-closed 503,
  no secrets in logs/events, auth on/off).
- [x] Keys and spend stay bounded: provider keys are server-side only; the
  access code, session tokens, bearer headers, and provider keys are never
  logged, traced, or returned to the browser; provider calls are metered before
  and after the adapter boundary; daily caps are enforced against the ledger
  and fail closed. Verified by unit/integration tests and live smoke; verified
  in this environment with the keyless demo provider (a keyed public deployment
  still requires the operator's own secrets and price table).

**Known M3 limitations:** no hosted public URL is deployed from this
repository (local Compose only; recipe in `docs/DEMO.md` §5); auth is one shared
access code with stateless bearer tokens and a process-local per-IP limiter, so
one API worker is assumed and there are no per-user accounts or roles; the
observability dashboard is visible to every signed-in user; there is no CSRF
token (the cookie is `HttpOnly; SameSite=Lax`, the API requires the
`Authorization` header, and mutations are same-origin server actions); the USD
spend cap only applies when input/output token prices are configured, otherwise
cost is reported as unavailable; request/provider ledgers have no automatic
retention job; the demo-provider ablations use lexical hash embeddings, so they
validate pipeline mechanics rather than live embedding quality; CI has run green
on GitHub Actions; the walkthrough video is silent (cursor-driven, no narration) and
recorded at 1280×800; the browser E2E and screenshots use the keyless local
provider, not a live LLM.

### Stretch (only after M3)

- MCP server exposing the study tools to external harnesses (for example DSH)
  using the same validation layer.
- Export to Anki; additional source types; audio overview.
- Cross-notebook search and synthesis.

## Experiment backlog

Each experiment states a hypothesis and a primary metric before running;
results go in `docs/EVALUATION.md` or the README table.

| ID | Experiment | Primary metric |
| --- | --- | --- |
| E1 | Fixed vs structure-aware chunking (size/overlap) | Recall@5, answer faithfulness |
| E2 | Embedding model comparison (multilingual) | Recall@10, MRR |
| E3 | Vector-only vs hybrid (RRF) vs hybrid + rerank | Recall@5, MRR, latency |
| E4 | Citation enforcement and refusal prompt variants | Invalid citations (must be 0), false refusal rate |
| E5 | Prompt-injection defences | Injection success rate (must be 0) |
| E6 | Agent budgets and tool descriptions | Tool correctness, steps, cost/answer |

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| 7.5 GiB laptop memory | Memory limits in Compose, no local models, no heavy infrastructure; measure before adding services |
| LLM/embedding API cost | Small golden set, token budgets, caching, spend cap before public demo |
| Provider differences | Single adapter boundary; record provider/model/config in traces and eval reports |
| Hallucinated or uncited answers | Server-side citation validation, refusal policy, groundedness and refusal evals |
| Prompt injection from sources or URLs | Treat documents as untrusted data, no secret/tool exfiltration paths, injection eval suite |
| Eval overfitting | Dev/test split, frozen dataset versions, human spot-checks, judge prompt versioning |
| Scope creep into an LMS | Explicit non-goals and milestone gates; portfolio value comes from the study loop and evidence |

## Working agreement

- One milestone at a time; a milestone is done only when its acceptance evidence
  exists in the repo or in a reported command output.
- Estimates are rough, not commitments: roughly 1–2 focused weekends per
  milestone for one developer (inferred, not measured).
- Decisions that change architecture or scope are recorded in
  `docs/ARCHITECTURE.md` (Decisions section) and reflected here.
