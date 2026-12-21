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

- Eval runner lives in `evals/` (M1), runnable as
  `uv run python -m evals.run --dataset evals/datasets/<name>.jsonl --config evals/configs/<config>.yaml --out evals/reports/<timestamp>-<config>.json`.
- It calls the real API layers/services with a live provider from `.env`
  (never in pytest). It records: dataset version + file hash, repo commit,
  config (models, chunker, retrieval, prompt versions, agent budgets), per-item
  raw outputs, metrics, latency, token usage, and timestamp.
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

## 6. Initial baseline plan (M1)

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

## 7. CI and regression gates

- `make check` (offline) always runs unit tests for deterministic scoring,
  citation validator, schema/validation, citation/refusal paths with fakes.
  No network, no keys, no LLM.
- M1 adds a **fast eval mode** with a small subset and deterministic fake
  provider for structural checks (citation validity, refusal shape, prompt
  injection refusal with scripted responses) that can run offline in CI.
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
