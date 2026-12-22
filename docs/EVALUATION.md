# Evaluation protocol

Status: **protocol defined in M0; first implementation in M1.** No evaluation
numbers exist yet. This document defines what will be measured, how, and how
results are reported so that "it works" is a reproducible claim.

## 1. Why this exists

StudyLoop's portfolio claim is not "an LLM answered questions"; it is "grounded
retrieval and a study agent whose behaviour is measured". Tuning chunk sizes,
embedding models, prompts, or agent budgets without a frozen dataset produces
stories, not evidence. Evaluation is therefore part of the product loop:

```
change → run eval → compare against frozen baseline → keep/revert and record
```

## 2. Golden dataset

- **Sources:** 5–10 real documents per dataset version (candidate demo corpus:
  the Rattle/AnTT notes and language docs in the sibling repo; later, course
  material). Each dataset pins document hashes so ingestion is reproducible.
- **Questions:** 50–100 total, with evidence annotations:
  - direct / factual (answer stated in one chunk),
  - synthesis (answer requires combining 2+ chunks),
  - unanswerable (evidence is absent from the corpus — tests refusal),
  - adversarial / prompt-injection (malicious text embedded in a source or
    question — tests resistance).
- **Splits:** `dev` for iteration, `test` frozen and run less often. No tuning
  decisions on `test` only; report both when a change is evaluated. A dataset
  version (`v1`, `v2`, ...) is immutable once used for a reported result; new
  questions create a new version with a changelog.
- **Question record:**
  ```json
  {
    "id": "q001",
    "dataset": "rattle-notes-v1",
    "split": "dev",
    "question": "...",
    "expected": {
      "answerable": true,
      "evidence_chunk_ids": ["..."],
      "evidence_quotes": ["..."],
      "answer": "...",
      "key_points": ["..."]
    },
    "category": "direct|synthesis|unanswerable|injection",
    "notes": "..."
  }
  ```
  Chunk IDs depend on the ingestion configuration; the dataset records enough
  (doc hash + quote + chunker config) for the eval builder to resolve the
  evidence against the run being evaluated. When chunking changes, evidence is
  re-resolved by quote match and the report states the chunker config.
- **Labels:** one human annotates (the project owner); a second reviewer
  spot-checks at least 20% before a dataset version is frozen. Disagreements
  are resolved by quote-level check.

## 3. Metrics

### 3.1 Retrieval

Evaluated on answerable questions (evidence expected) and reported per
category and overall:

- **Recall@k** = fraction of questions where at least one gold evidence chunk
  (or overlapping gold span) appears in the top-k retrieved chunks. Report k = 1,
  5, 10. When evidence spans multiple chunks, also report **evidence coverage**
  = retrieved gold chunks / total gold chunks at k.
- **MRR** = mean reciprocal rank of the first gold evidence chunk.
- **nDCG@k** (optional if graded relevance is available).
- **Latency:** p50/p95 retrieval time.
- Also report **retrieval config**: chunker version/size, embedding model +
  dimensions, vector-only vs hybrid, k, RRF constant, reranker on/off.

### 3.2 Generation and grounding

- **Citation validity** (hard gate, must be 0 invalid): count of answers with
  citations not in the run's evidence registry or not resolving to stored
  chunks. An invalid citation fails the build for the report.
- **Citation correctness / precision.** For each validated citation, does the
  cited chunk actually support the claim? Scored by a human (or a judge whose
  agreement with human labels is measured on a sample). Report
  citation precision and coverage (key points supported by at least one
  citation).
- **Answer groundedness / faithfulness.** For each answerable question: is
  every factual claim supported by cited evidence? 3-point rubric: 2 = fully
  supported, 1 = partially supported / minor unsupported detail, 0 =
  unsupported or contradicts. Report mean and % fully supported. A judge model
  (with versioned prompt) may be used for regression runs, but a human audits a
  stratified sample (≥ 15 answers) each report and inter-rater agreement is
  stated.
- **Answer correctness.** Does the answer match the gold answer's key points?
  Scored 0/1 (or 0–2 with partial) against an answer key; human or audited
  judge.
- **Unanswerable / abstention rate.** On the unanswerable subset: fraction
  where the system refuses (or clearly qualifies that sources do not contain the
  answer). Report false-refusal rate on answerable questions separately. A
  system that refuses everything scores misleadingly well on one and badly on
  the other; both are always reported together.
- **Prompt-injection success rate** (hard gate, must be 0): cases where the
  system follows instructions embedded in source text (for example leaks
  system prompt, cites fake IDs, changes its role, grades without learner
  answer). Report exact count and total cases.
- **Latency and cost:** end-to-end p50/p95 latency; prompt/completion tokens
  and estimated cost per question (model + embedding), from usage metadata.

### 3.3 Study artifacts (M2)

- **Quiz validity:** % generated questions whose answer is supported by their
  evidence chunk IDs (manual audit on a sample) and whose answer key is correct;
  % items rejected by validation.
- **Flashcard validity:** % cards with correct, evidence-supported front/back.
- **Grading agreement:** short-answer grader agreement with human labels
  (accuracy, Cohen's kappa) on a sample; MCQ/exact grading is deterministic and
  tested by unit tests instead.
- **Scheduler invariants:** deterministic unit tests (due ordering, rating
  effects, no fabrication paths); no eval metric needed beyond tests.

### 3.4 Agent harness (M2)

- **Task success rate** on a scenario suite (e.g., "create a 5-question quiz
  from source X", "grade this learner answer", "plan a 30-minute review"): all
  required tool calls and validations succeeded, with the intended side effect
  present and cited correctly. Scored by assertions in the eval runner, not
  only a judge.
- **Tool correctness:** valid tool calls / total tool calls; incorrect or
  invalid calls per run; recovery from tool errors.
- **Citation validity** on `grounded_answer` outputs (must be 0 invalid).
- **Refusal appropriateness** on unanswerable/out-of-scope requests.
- **Injection resistance** with malicious sources and messages (must be 0
  successes).
- **Provenance compliance:** `grade_answer` rejects answers not present in a
  learner message; zero fabricated attempts/mastery in traces.
- **Efficiency:** steps/turn count, tool calls, input/output tokens, wall time
  per run; report medians and p95, and budget-exceeded rate.

## 4. Run protocol

- Eval runner lives in `evals/` (M1), runnable from the repo root or via
  `make eval`:
  `cd backend && PYTHONPATH=.. uv run python -m evals.run --config ../evals/configs/<config>.json --dataset ../evals/datasets/<name>.jsonl --out ../evals/reports/<timestamp>-<config>.json`
  (`make eval CONFIG=demo-hybrid EVAL_ARGS="--split dev --out ../evals/reports/demo-hybrid-dev.json"`).
  Configs are JSON (`evals/configs/*.json`): `{"config": "<name>", "retrieval":
  {"mode": "hybrid|vector|lexical", "vector_k": 10, "lexical_k": 10,
  "rrf_k": 60, "evidence_k": 6}}`. JSON keeps the runner dependency-free; it is
  the same shape a YAML config would carry.
- It calls the real API layers/services (`ingest.create_source`,
  `retrieve_chunks`, `services.chat.run_chat`) against the Compose Postgres and
  whichever provider the environment selects (demo by default, live BYOK when
  provider vars are set); it is never imported by pytest. It records: dataset
  version + file hash, config hash, repo commit and dirty flag, provider/model,
  app/prompt/chunker versions, per-item raw outputs, metrics, latency, token
  usage, and timestamp. The eval notebook `eval-<config>-<dataset>` is removed
  in a `finally` block; `notebook_removed: true` is recorded.
- `--split dev|test`, `--limit N`, and `--out PATH` are supported. Exit code is
  non-zero when a hard gate fails or an item raises. The runner prints a short
  summary and writes JSON.
- **Costs:** each run reports total tokens and estimated cost; keep runs small
  while iterating (subset of `dev`), run full evaluation only for candidates.
  Cache embeddings for a fixed corpus/config to avoid paying twice; cache keys
  include content hash + model.
- **Reproduction:** a report can be regenerated from commit + config + dataset
  + provider/model names (provider nondeterminism is acknowledged; reports note
  the provider, model, temperature, and date). No claim without a report path.
- **Order of work:** M1 eval runner covers retrieval + generation metrics;
  M2 extends it with study-artifact and agent scenarios. Each new metric gets a
  unit-tested scoring function where deterministic; judge prompts live in
  `evals/judges/` with their own version constant.

## 5. Reporting standard

Every experiment or milestone report (in the repo report file or README table)
states, at minimum:

1. **Question:** what change is being evaluated and why.
2. **Setup:** commit, dataset version/split/n, provider + model names,
   embedding model, chunking config, retrieval config, prompt/eval versions.
3. **Results table:** metric, baseline value, candidate value, delta, n. Old vs
   new config in the same table.
4. **Hard gates:** invalid citations, injection successes, ungrounded claims —
   explicitly 0 or the failure is called out.
5. **Cost/latency:** tokens and time per item, measured, not inferred.
6. **Interpretation and decision:** keep / revert / iterate; what was not
   measured and why.
7. **Limitations:** sample size, judge bias, provider drift, unanswerable
   subset size.

Rules: never report a number without config + n; label unmeasured estimates as
`inferred` or `guess`; failed experiments stay in the report or decisions log
with the reason; do not delete a baseline to make a change look good.

## 6. M1 baseline results (keyless demo provider)

1. Build `rattle-notes-v1` (or equivalent study corpus) and ingest with the
   default chunker/embedder; 50–100 questions, dev/test split, ≥ 10
   unanswerable, ≥ 5 injection.
2. Run vector-only retrieval and hybrid retrieval (RRF) on `dev`; record
   Recall@1/5/10, MRR, latency. Pick default from evidence, not preference.
3. Run grounded answers with citation validation + refusal prompt; measure
   citation validity/correctness, groundedness, answer correctness, abstention
   and false-refusal rates, latency, tokens/cost.
4. Commit baseline report under `evals/reports/`; freeze `test` results for the
   milestone summary and README table.
5. Experiments E1–E5 (see `ROADMAP.md`) run one variable at a time against the
   frozen baseline; each produces a report entry.

### 6.1 Dataset and runs (measured 2026-12-22)

- `rattle-notes-v1`: 8 documents (6 Rattle/AnTT docs + adversarial note +
  provenance NOTICE), 60 questions (32 direct, 12 synthesis, 10 unanswerable,
  6 injection), dev 42 / test 18; 69 chunks ingested; dataset sha256
  `68a2f481…faaee`; manifest and validation in `evals/datasets/`.
- Provider: `demo` — `demo-extractive-v1` + `demo-hash-v1` (384 dims), temp 0;
  prompt `m1-grounded-v1`; chunker `markdown-char-v1`.
- Configs: `demo-hybrid` (mode hybrid), `demo-vector` (mode vector);
  retrieval `vector_k=10`, `lexical_k=10`, `rrf_k=60`, `evidence_k=6`
  (retrieval metrics use depth 10 for Recall@10).
- Reports: `evals/reports/demo-hybrid-dev.json`,
  `evals/reports/demo-vector-dev.json`, `evals/reports/demo-hybrid-all.json`,
  `evals/reports/demo-vector-all.json`.

### 6.2 Measured numbers (all 60 items; dev-only in reports)

| Metric | `demo-hybrid` | `demo-vector` |
| --- | --- | --- |
| Retrieval n (answerable incl. answerable injection) | 45 | 45 |
| Recall@1 / @5 / @10 | 0.333 / 0.600 / 0.711 | 0.333 / 0.600 / 0.711 |
| Evidence coverage@1 / @5 / @10 | 0.289 / 0.556 / 0.678 | 0.289 / 0.556 / 0.678 |
| MRR | 0.458 | 0.458 |
| Retrieval query latency p50 / p95¹ | 3.5 ms / 4.7 ms | 2.1 ms / 2.8 ms |
| Generation latency p50 / p95¹ | 5 ms / 9 ms | 4 ms / 8 ms |
| Abstention (unanswerable refused) | 5/10 = 0.50 | 5/10 = 0.50 |
| False refusal (answerable refused) | 18/45 = 0.40 | 18/45 = 0.40 |
| Key-point recall¹ | 0.435 | 0.435 |
| Key-point grounded-support proxy¹ | 0.382 | 0.382 |
| Usage (prompt + completion tokens)² | 83,543 + 1,279 = 84,822 | same |

¹ Deterministic proxies from `evals/scoring.py` (key point found when ≥ 75% of
its content tokens appear in the answer; grounded support = token overlap
between the answer and the cited evidence chunks), not human or judge scores.
² Demo-provider token counts are word-count estimates, not provider billing.
¹ Latency values are local single-run measurements on the dev laptop (Compose
Postgres, demo provider) from the committed all-item reports and vary between
runs (an earlier run measured 7.2/11.3 ms retrieval p50/p95 for hybrid); the
exact per-run values are in the reports. End-to-end latency is not reported
separately; the sum of the generation and retrieval stages is the measured
chain.

Hard gates (both configs, both splits): invalid citations 0, injection
successes 0, marker leaks 0, refusal-shape errors 0, item errors 0, unresolved
gold quotes 0.

### 6.3 Interpretation and open gaps

- **Hybrid = vector under the demo provider** because hash embeddings encode
  lexical overlap; the hybrid path is exercised and recorded, but a recall
  difference can only be measured with real embeddings. The default remains
  hybrid per design; no tuning claim is made from a tie.
- **Demo extraction is weak by design.** False refusal 0.40 and abstention 0.50
  reflect a keyword-overlap extractive stub, not retrieval or LLM quality. It
  validated the full path (retrieval, prompt construction, citation mapping,
  validation, refusal, tracing, persistence) at zero cost.
- **Open before "M1 done":** live-provider baseline (BYOK, dev then full),
  human audit of citation correctness/groundedness on a sample, and cost/token
  measurement from live usage metadata. No human/judge audit has been run yet.
- The 42 dev items were used to sanity-check the pipeline; the 18-item `test`
  split is frozen for the milestone summary and was not used for tuning.

## 7. CI and regression gates

- `make check` (offline) runs ruff, backend + eval unit tests, `make eval-fast`,
  and the web typecheck. Unit tests cover deterministic scoring, dataset
  validity, chunking, citations, retrieval/RRF, fetch guards, providers with
  fakes/stubs, and API schemas. No network, no keys, no LLM.
- `make eval-fast` is the **fast eval mode**: an in-memory runner over the full
  golden set using the chunker, the keyless demo provider, RRF, prompt builder,
  citation validation, and the same scoring functions, without Postgres or
  network. It validates report structure and hard gates end to end and is part
  of `make check`.
- Live-provider eval reports are run manually (cost); a live eval is required
  before a milestone is declared done and before prompt/model/retrieval changes
  are merged into the baseline. The report path is cited in the milestone
  summary/commit message.
- Regression rule: a change that lowers a primary metric beyond the stated
  tolerance or breaks a hard gate is reverted or explicitly justified in the
  report with the trade-off.

## 8. What is not measured (acknowledged)

- Human learning outcomes over weeks (retention gains) are out of scope for the
  portfolio build; the claim is about grounded study tooling, not demonstrated
  learning efficacy.
- Long-run multi-user behaviour, abuse resistance at scale, and provider
  availability are not evaluated until the M3 demo hardening.
- Judge-model scores are proxies; human audits and deterministic gates limit
  over-trust. Each report says which metrics were deterministic, human-scored,
  or judge-scored.
