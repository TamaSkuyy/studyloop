# Design: Seal & Paper

Visual direction for StudyLoop's UI. Read this before adding screens, components,
or colors; the tokens and rules here are the baseline for M1 and M2. This file
records the palette source, the reasoning, and what was verified.

**One-line concept:** butter-cream paper, sumi-black ink, a carmine seal and
red-ink annotations in the margin, with green reserved for "this is verified and
working". It should feel like a well-kept study notebook or a publisher's
colophon, not like a generic AI dashboard.

## Palette source: Wada Sanzo

The palette is anchored in **Sanzo Wada's _A Dictionary of Color Combinations_**
(_Haishoku Sōkan_, 1933–34). Three two-color combinations from the dictionary
do the structural work, plus one supporting color for warnings:

| Role | Wada Sanzo combination (wscolors.com ID) | Colors |
| --- | --- | --- |
| Paper + ink | **#193** | Sulpher Yellow `#f5ecc2` + Black `#111314` |
| Paper + annotation | **#149** | Sulpher Yellow `#f5ecc2` + Carmine Red `#a62c37` |
| Marginalia + status | **#217** | Ivory Buff `#ebd3a2` + Dusky Green `#004f46` |
| Warning support | single color (#33) | Hay's Russet `#793327` |

Sources checked on 2026-12-21:

- Colors (159): <https://wscolors.com/colors> — e.g.
  [`/colors/f5ecc2`](https://wscolors.com/colors/f5ecc2),
  [`/colors/111314`](https://wscolors.com/colors/111314),
  [`/colors/a62c37`](https://wscolors.com/colors/a62c37),
  [`/colors/ebd3a2`](https://wscolors.com/colors/ebd3a2),
  [`/colors/004f46`](https://wscolors.com/colors/004f46),
  [`/colors/793327`](https://wscolors.com/colors/793327).
- Combinations (348): <https://wscolors.com/palettes> — palette #149, #193,
  and #217 were checked against the site's card index.

Hex values are the digital readings used by wscolors.com; printed swatches in
the 1933–34 book differ slightly by ink and paper (inferred — the book itself
was not consulted). Everything below is built from these six named Wada colors
plus mechanically derived tints and text tones.

## Why "Seal & Paper" for StudyLoop

StudyLoop is an evidence-first study workspace. The visual system borrows the
two marks of a corrected manuscript: a **seal** that says this has been checked,
and **red-ink annotations** that point at the evidence. That maps directly onto
the product's promises:

- **Seal red (Carmine Red)** marks the brand, citations/emphasis, and
  annotations ("evidence in view", checkmarks, step indices). It is not a
  generic alarm red.
- **Ink black (Black)** carries the argument: headings, body, rules.
- **Paper (Sulpher Yellow) and marginalia (Ivory Buff)** separate the page from
  its notes without a card-shadow or glass effect.
- **Dusky Green** stays semantic: healthy, running, connected, verified. It is
  not decoration.
- **Hay's Russet** is the warning ink — brown-russet, not orange, so it reads as
  a caution on paper rather than a browser alert.

### Candidates considered

Three directions were prototyped against the real M0 page at 1280×800 before
choosing (prototypes were throwaway; the result is the live page):

| Candidate | Anchor combinations | Assessment |
| --- | --- | --- |
| **A — Ivory & Pine** | #217 Ivory Buff + Dusky Green, extended with Sulpher Yellow and Deep Slate Green | Calm and readable, but lands in the familiar warm-cream + forest-green editorial look. Not distinctive enough; close to the palette it replaced. |
| **B — Field Notebook** | #202 Sulpher Yellow + Pinkish Cinnamon + Olive + Deep Slate Olive | Warmer and more unusual, but the large Pinkish Cinnamon marginalia panel dominated the page, and Olive `#837e31` is too light to carry small text on Sulpher Yellow. Needed too many workarounds to keep hierarchy. |
| **C — Seal & Paper** ✅ | #193 Sulpher Yellow + Black, #149 Sulpher Yellow + Carmine Red, #217 Ivory Buff + Dusky Green, Hay's Russet | Chosen. Clear paper/ink/annotation roles, high contrast without shouting, a memorable seal mark, and status green stays semantic. Works flat: no gradients, shadows, or glass. |

## Design principles (anti-slop rules)

Rules for every future StudyLoop screen:

1. **Flat surfaces, strong typography.** Paper and ink carry the design. No
   gradient blobs, no glassmorphism, no glow shadows, no stock "AI" purple or
   indigo, no decorative animation.
2. **One accent, with a job.** Carmine Red is for the brand seal, links,
   emphasis, annotations, and active states. Primary actions use ink fill with
   paper text; red is not a default button color. Destructive/error states use
   the deeper `--red` family and must carry a text label.
3. **Status is semantic and labeled.** Dusky Green = healthy/verified; Hay's
   Russet = degraded/warning; red = error/unreachable. Every status also has a
   word; never color alone.
4. **Stamps, not pills.** Statuses, milestones, and counters are rectangular
   stamps (2px radius, mono uppercase, square dot). Cards are flat bordered
   sheets (4px radius, 1px line). No `border-radius: 999px` everywhere.
5. **System fonts only.** No webfont network requests. Serif for display and
   reading; system sans for UI/body; mono uppercase for labels and stamps. Track
   display type tight, body type normal.
6. **Margins are for notes.** Ivory Buff + a carmine left rule is the "margin
   note" surface; use it sparingly for guidance, not for every panel.
7. **No decoration that costs a request.** Inline SVG marks only; one icon
   language (hand-drawn line paths, 2px stroke) when icons are needed.
8. **Quiet motion.** The M0 page deliberately has no transitions or animations.
   When motion is added, follow the Apple-style rules in the repository practice:
   transform/opacity only, interruptible, reduced-motion respected; never
   `transition: all`.
9. **English UI copy.** Concise, sentence case for prose, Title Case for
   headings/labels/buttons, active voice, no exclamation marks, no filler.
10. **Verify visually.** Screenshot the changed page at 1280×800 and at 390px
    width, tab through keyboard focus, and check contrast before calling a
    visual change done.

## Tokens

Defined in `web/app/globals.css` `:root`. Exact Wada colors are marked **W**;
everything else is a derived tone.

| Token | Value | Source | Typical use |
| --- | --- | --- | --- |
| `--paper` | `#f5ecc2` | **W** Sulpher Yellow | Page canvas |
| `--paper-deep` | `#ebd3a2` | **W** Ivory Buff | Margin-note panel |
| `--ink` | `#111314` | **W** Black | Headings, body, rules, primary fills |
| `--ink-soft` | `#3a3d3a` | derived | Secondary body text; strong-muted |
| `--muted` | `#59584e` | derived | Helper/meta text; adjusted from `#605f55` to meet AA on paper-deep |
| `--card` | `#fffdf4` | derived | Flat sheet surfaces |
| `--line` | `#d9cba1` | derived | Hairline dividers |
| `--line-strong` | `#bcab7e` | derived | Sheet borders, footer rule |
| `--accent` | `#a62c37` | **W** Carmine Red | Brand seal, links, annotations, emphasis |
| `--accent-strong` | `#8a1f29` | derived | Link hover / active |
| `--accent-soft` | `#f1d9d0` | derived | Soft accent tint |
| `--amber` | `#793327` | **W** Hay's Russet | Warning text/icon |
| `--amber-soft` | `#f1e0c6` | derived | Warning stamp fill |
| `--red` | `#8a1f29` | derived | Error/unreachable text/icon |
| `--red-soft` | `#f3d8cf` | derived | Error stamp fill |
| `--ok` | `#004f46` | **W** Dusky Green | Success/healthy text/icon |
| `--ok-soft` | `#dce7dc` | derived | Success stamp fill |
| `--ok-line` | `#b7ccc2` | derived | Success stamp border |
| `--warn-line` | `#dcc4a2` | derived | Warning stamp border |
| `--error-line` | `#e0bdb3` | derived | Error stamp border |
| `--focus` | `#a62c37` | **W** Carmine Red | `:focus-visible` outline |
| `--radius` / `--stamp-radius` | `4px` / `2px` | derived | Sheets / stamps |

Backgrounds are a single filled sheet; the old radial gradient washes were
removed. No box-shadow is used anywhere.

## Typography

| Role | Stack | Size / tracking |
| --- | --- | --- |
| Display & reading serif | `"Iowan Old Style", "Palatino Linotype", Palatino, "Book Antiqua", Georgia, "Times New Roman", serif` | Hero `clamp(2.55rem, 6.6vw, 4.45rem)`, line-height 1.02, tracking -0.02em; h2 `1.24rem`; h3 `1.4rem`; lede `1.04rem`; note `1.06rem` serif |
| UI / body sans | `ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif` | Base 1rem / 1.6; ticks `0.925rem`; steps `0.93rem` / `0.86rem`; footer `0.82rem` |
| Labels & stamps mono | `ui-monospace, "SFMono-Regular", Menlo, Consolas, "Liberation Mono", monospace` | Labels/kickers `0.7rem` uppercase, tracking 0.12em; stamps `0.7rem` uppercase, tracking 0.07em, weight 600; tabular numerals |

The hero's second line is a block-level italic emphasis ("*evidence in view.*")
in Carmine Red, echoing a red-ink underline. Headings use `text-wrap: balance`;
long body copy uses `text-wrap: pretty`. No fonts are fetched over the network.

## Component notes

- **Masthead:** 1px ink rule beneath; brand = carmine seal (`S` in italic serif,
  paper-colored) + serif wordmark; milestone is an inverted ink stamp.
- **Hero:** carmine rule + mono eyebrow; serif display with italic carmine
  second line; lede capped at 640px.
- **Stack status sheet:** flat card; rectangular stamps with a 5px square dot;
  status rows stack on narrow screens (text block above stamp) so stamps never
  squeeze copy.
- **Margin-note panel:** Ivory Buff sheet with a 3px carmine left border,
  carmine square labels, and a 28×2px carmine rule between notes.
- **Shipped ticks:** hand-drawn carmine checkmark (CSS rotated border); hairline
  dividers.
- **Next-up steps:** numbered paper tags (`01`–`04`) with carmine numerals.
- **Footer + colophon:** hairline rule, then a dashed rule with the six swatches
  (Carmine Red, Sulpher Yellow, Black, Ivory Buff, Dusky Green, Hay's Russet)
  and the Wada Sanzo credit.
- **Skip link:** off-screen until focused, then a carmine-outlined ink chip at
  the top-left; jumps to `<main id="main">`.

### M1 additions (library + workspace)

- **Library:** same masthead/hero language, compact (`hero-compact`, stamp
  `M1 · GROUNDED RETRIEVAL`); two-column grid of flat sheets: "New Notebook"
  form + "Your Notebooks" list. Notebook rows are paper-colored rows with a
  linked serif title, mono meta (`n sources · Updated …`), a green readiness
  stamp, and an ink-outlined "Open notebook →" button. Empty state is an Ivory
  Buff inset with a carmine left rule.
- **Workspace:** header row with back link, serif notebook title, provider
  stamp, mono metadata; two columns: Sources sheet (add-source form + source
  list) and Ask sheet (provider note, conversation toolbar, chat thread,
  question textarea). `workspace-grid` stacks at 820px; source list and chat
  are separate sheets so long sources never push the question box.
- **Forms:** labels are sans semibold; inputs are `--card` sheets with 1px
  `--line-strong` border, 4px radius, ink focus ring (`:focus-visible`), file
  input styled with an ink-outlined picker; hints in muted mono-adjacent text;
  submit buttons are ink fills with paper text (`button-primary`), "Ask" uses a
  quiet outlined button. Every action has an inline `form-message` in
  ok/warn/error colors (icon-free text + stamp dot, not color-alone).
- **Chat thread:** each turn is a flat sheet (`--card`) with a label row
  (`You asked` / `StudyLoop`), serif question, sans answer body, inline
  carmine `[E1]` citation chips (underlined, anchor targets), and a citations
  list of `--paper` rows with a 3px carmine left rule: `E1 — Source · heading
  (chunk n)` + snippet. Refusals show an `INSUFFICIENT EVIDENCE` stamp, the
  canonical refusal text, and no citations. Metadata line (`n chunks retrieved ·
  hybrid · provider`).
- **Stamps:** rectangular, 2px radius, mono uppercase, 5px square dot. Green =
  healthy/ready/cited; Hay's Russet = provider/warning/insufficient evidence or
  degraded; red = error; ink = neutral (`M1 · …`, `Demo provider` is russet).
  Stamps never rely on color alone: each carries a word.
- **Error panel:** `ApiErrorPanel` uses the red soft tint + red left rule +
  `error-panel-message`; actions offer retry/back. It uses the server's safe
  `detail` text, never stack traces or secrets.
- **Provider disclosure:** on the library hero and above the chat, the demo
  provider is stated in a russet note (`Demo provider (no API key): extractive
  answers; citations are still validated.`). This is a trust element, not
  decoration.
- The status page from M0 is retired; its components (stack status sheet,
  margin-note panel, ticks, step tags, swatches) remain in `globals.css` as the
  design system and visual history (`docs/screenshot-m0.jpg`).

### M2 additions (study workspace)

Scope: `web/**` only. Extends the M1 "Seal & Paper" system with **no new
palette colors (0 new hex values), no gradients, shadows, glass, or webfonts**.
M2 CSS is one commented section in `web/app/globals.css` ("M2 — Study
workspace", lines ~1734–3330) reusing existing tokens (`--ink`, `--ink-soft`,
`--muted`, `--paper`, `--paper-deep`, `--card`, `--line`, `--line-strong`,
`--accent`, `--red`/`--red-soft`, `--ok`/`--ok-soft`/`--ok-line`,
`--error-line`, `--focus`, `--serif`/`--sans`/`--mono`, `--radius`,
`--stamp-radius`).

- **Tabs:** the workspace header now has section tabs directly under the
  notebook title: **Library · Quizzes · Review · Progress · Assistant**
  (`.study-tabs` / `.study-tab`, `aria-current="page"` on the active tab,
  accent underline matching the M1 active-rule motif). URL state is `?tab=`;
  Library stays the default and keeps the M1 Sources + Ask panels intact. The
  library masthead stamp reads `M2 · Study loop`; home hero copy names the full
  loop ("THE GROUNDED STUDY LOOP") including the provenance promise ("never
  invents ratings or attempts").
- **Layout:** `.study-grid` / `.study-column` (two-column workspace, single
  column < 900px), `.progress-grid`, `.assistant-grid`; panels reuse `.panel`,
  `.panel-head`, `.panel-note`, `.empty-state`, `.button*`, `.field`, `.stamp*`,
  `.inline-link`, `.feedback-*`, `.chat-status`. `.quiz-kicker` labels card and
  session state without adding a new visual weight. Stat tiles
  (`.stat-grid` / `.stat-card` / `.stat-label` / `.stat-value` / `.stat-note`)
  are shared by Review deck and Progress totals.
- **Quizzes** (`.quiz-runner`, `.quiz-list`, `.quiz-summary-*`): radio option
  rows (`.quiz-option`) with `A/B/C/D` key chips; graded state reuses M1
  correct/incorrect semantics (`.quiz-feedback-correct` = `--ok-soft` /
  `--ok-line`; wrong = `--red-soft` / `--error-line`) plus stamps for
  `YOUR ANSWER` / `CORRECT ANSWER`; `.quiz-progress` is a `role="progressbar"`
  with accent fill. Feedback shows score, grading mode ("Answer key" / "Model
  grading"), learner answer vs correct answer, mastery change (`0% → 100%`),
  explanation, and evidence chunks. Summary uses `.quiz-summary-stats`,
  per-question review (`.summary-item`), and actions. Loading and
  next-question announcements use `role="status" aria-live="polite"`.
- **Flashcards + FSRS review** (`.review-session`, `.review-card`,
  `.review-back-wrap`, `.rating-row`, `.rating-button`): front/back card with a
  dotted rule and `BACK` overline; the revealed answer sits in an `aria-live`
  region. Four `.rating-button`s (`data-rating` 1–4: Again / Hard / Good / Easy
  with one-word hints) use a neutral card surface and an accent focus/hover
  border — no color-coded right/wrong because ratings are learner evidence,
  not grades. Copy states ratings drive FSRS scheduling only and never change
  mastery. The caught-up state is an empty-state panel with next due time and
  "Check for due cards".
- **Review keyboard/focus model:** after revealing the back, focus moves to the
  rating group (`role="group" aria-label="Rate your recall"`, `tabIndex={-1}`),
  not to the first rating button — focusing a button there let the same Enter
  keypress that activated "Show answer" also activate "Again" before the
  answer was read. One Tab reaches Again, two Hard, etc. After rating, focus
  moves to the next "Show answer"; after the last card it moves to the "All
  caught up" heading. Verified by real keyboard runs.
- **Progress / mastery** (`.progress-view`, `.concept-list`, `.mastery-meter`):
  five stat tiles (Due now, Total cards, Quizzes, Attempts, Accuracy), then
  "Concepts & mastery" with a horizontal meter per concept (`.mastery-meter` +
  `.mastery-fill`, `role="progressbar"` with `aria-valuenow/min/max`, accent
  fill on `--paper-deep` track), `attempts · correct · due` meta, and "Recent
  attempts" (`.attempt-item` with correct/incorrect stamps, score, grading
  mode, time). Honest empty states: "Not assessed yet" with no recorded
  attempts; mastery starts at 0% and only quiz attempts move it.
- **Notes** (`.note-list`, `.note-item`, `.note-content`, `.note-citations`):
  agent notes are records with an `AGENT NOTE` stamp, timestamp, "View run"
  link, Markdown-free pre-wrapped text, and a "Sources" citation block.
  Inline `[chunk_id]` markers in saved note text resolve to `S#` citation
  chips anchored to the Sources list, matching the assistant's `C#` chips.
- **Study assistant** (`.assistant-view`, `.chat-thread`, `.turn`,
  `.prompt-chips`, `.run-badges`, `.run-list`, `.run-link`): chat turns show
  the question, the answer through `AnswerContent` (inline `[chunk_id]` markers
  resolve to `C#` chips, keeping M1 `[E#]` behavior), citations, and run badges
  (status stamp `COMPLETED`/`REFUSED`/budget/invalid/error + result-kind label;
  error code only when present). Suggested prompt chips ("Quiz me on this
  notebook", "What should I review?", "Plan a 20-minute session", "Make
  flashcards from my sources", "Write a note on the key ideas") and a
  placeholder naming the assistant's abilities. Run history (newest 20)
  selects a run; the trace panel (`.trace-panel`, `.trace-steps`,
  `.trace-toolcalls`, `.trace-json`, `.trace-side-effect`) discloses steps,
  tool calls with args/result summary, tokens in/out, latency, cost ("cost
  unavailable — no price table" when `cost_usd` is null, never a fabricated
  number), error details, and side-effect payloads (e.g. `note_id`, `quiz_id`).
- **Responsive:** tabs wrap to two rows at 390px; 2-column grids collapse to
  one column < 900px; the rating row 4→2 columns on narrow widths; evidence
  chunks and JSON wrap or scroll without page overflow. Verified at 390×844:
  `document.documentElement.scrollWidth === 390` on all five tabs and zero
  elements extending past the viewport.
- **Contrast/focus:** M2 text reuses existing M1 token pairs on paper/card/soft
  surfaces; `:focus-visible` keeps the 2px `--focus` ring; buttons keep
  `min-height` ≥ 44px tap targets; `prefers-reduced-motion` and
  `prefers-contrast` blocks were extended for M2 selectors.

## Accessibility and states

Measured with a WCAG 2.x relative-luminance script (2026-12-21):

| Pair | Ratio | AA normal text |
| --- | --- | --- |
| `--ink` on `--paper` | 15.67:1 | pass |
| `--ink` on `--card` | 18.28:1 | pass |
| `--ink` on `--paper-deep` | 12.75:1 | pass |
| `--ink-soft` on `--paper` | 9.25:1 | pass |
| `--ink-soft` on `--card` | 10.80:1 | pass |
| `--ink-soft` on `--paper-deep` | 7.53:1 | pass |
| `--muted` on `--paper` | 6.03:1 | pass |
| `--muted` on `--card` | 7.03:1 | pass |
| `--muted` on `--paper-deep` | 4.90:1 | pass (tightest pair) |
| `--accent` on `--paper` | 5.82:1 | pass |
| `--accent` on `--card` | 6.79:1 | pass |
| `--accent` on `--accent-soft` | 5.13:1 | pass |
| `--amber` on `--paper` | 7.63:1 | pass |
| `--amber` on `--amber-soft` | 7.00:1 | pass |
| `--red` on `--red-soft` | 6.73:1 | pass |
| `--ok` on `--ok-soft` | 7.48:1 | pass |
| `--ok` on `--paper` | 8.00:1 | pass |
| `--paper` on `--accent` | 5.82:1 | pass |
| `--paper` on `--ink` | 15.67:1 | pass |

A first `--muted` candidate (`#605f55`) measured 4.40:1 on `--paper-deep` and
was darkened to `#59584e` (4.90:1).

States:

- **Healthy:** global `/api/health` returns 200 and DB check is `ok`: the
  overall and per-row stamps are green (`--ok` / `--ok-soft`), labelled
  `All systems nominal`, Running, Healthy, Connected.
- **Degraded:** API answers (503) with DB check not `ok`: Hay's Russet warn
  stamps (`Degraded`, `Check failed`), web stamp still green.
- **Unreachable:** web cannot reach the API: red error stamps (`API unreachable`,
  `Unreachable`, `Unknown`), and detail copy says status is unknown.
- All three states were rendered against stub health endpoints and checked in
  the browser. Stamps always include a text label plus the square dot.
- `prefers-reduced-motion: reduce` disables scroll behavior; the page has no
  animations. `prefers-contrast: more` strengthens hairlines and lifts `--muted`
  to `--ink-soft`.
- `color-scheme: light` and `theme-color: #f5ecc2` are declared in the layout
  viewport export.

M1 state coverage (same tokens, no new colors):

- **Workspace healthy:** sources form + list with READY stamps; chat empty
  state; provider note; ask form enabled.
- **Cited answer:** carmine `[E1]` chip, citation card with chunk snippet and
  rank meta; form status "Answer ready with 1 citation."
- **Insufficient evidence / refusal:** russet `INSUFFICIENT EVIDENCE` stamp,
  refusal text, no citation chips, "No citations." status.
- **Form validation / API error:** inline error message in the form; workspace
  load failures show `ApiErrorPanel` (subagent stub-runtime check; not re-run
  against a degraded live M1 stack).
- **Mobile 390px:** library header/hero and workspace header/source sheet top
  checked in a 390px iframe; text wraps without horizontal overflow. Long chat
  answers at 390px were not re-checked.
- **Focus:** global `:focus-visible` ring applies to inputs, buttons, links,
  chips; skip link verified in M0; no interactive element relies on hover only.

## Verification

- `pnpm typecheck` and `pnpm build` pass in `web/` (Next.js 16.5.3) — measured
  2026-12-21.
- Browser (Chromium, 1280×800): healthy, degraded (503 stub) and unreachable
  (closed port) states checked; skip link appears on first `Tab` with a visible
  focus outline; page checked at 390px width inside a mobile viewport for
  wrapping and stamp stacking.
- Screenshot: `docs/screenshot-m0.jpg` (M0 healthy page, 1280×800).
- M1 (2026-12-22): `pnpm typecheck` and `pnpm build` pass; Compose stack built
  and ran with `make smoke` passing; browser (Chromium 1280×800) verified
  create notebook → add Markdown source → cited answer → refusal, plus a real
  API prompt-injection query returning a refusal with no marker leak. Library
  and workspace screenshots: `docs/screenshot-m1-home.jpg`,
  `docs/screenshot-m1-workspace.jpg`. 390px header/workspace wrap checked via
  an iframe preview wrapper.
- M2 (2026-12-22): `pnpm typecheck` clean and `make check` exit 0. Real
  Chromium E2E at <http://127.0.0.1:3100> on a clean demo notebook
  (`Photosynthesis & Respiration`, 3 sources) verified: quiz generate (3 Qs) →
  Q1 correct (MCQ key), Q2 wrong short answer (`mitochondria` vs
  `chloroplasts`, model grading score 0.00), Q3 correct → summary 67% / 2 of 3,
  mastery shown 100%→50% in feedback; generate 5 flashcards → 3 rated Easy
  (scheduled 8 days out) → deck DUE NOW 2, TOTAL CARDS 5; Progress shows DUE
  NOW 2, TOTAL CARDS 5, QUIZZES 1, ATTEMPTS 3, ACCURACY 67%, concept mastery
  67%, recent attempts, and the agent note with `S1`–`S3` chips + Sources;
  Assistant produced a cited grounded answer with trace, a note-creating study
  action with `write_note` side effect, and a refusal on an off-topic query
  (no citations); 390×844 has zero horizontal overflow on all five tabs.
  Screenshots: `docs/screenshot-m2-quiz.jpg`,
  `docs/screenshot-m2-review.jpg`,
  `docs/screenshot-m2-progress.jpg`,
  `docs/screenshot-m2-assistant.jpg`, `docs/screenshot-m2-mobile.jpg`,
  `docs/screenshot-m2-mobile-workspace.jpg`; M1 home/workspace refreshed with
  the M2 masthead, tabs, and a clean library.
- Final Compose check from `/home/sekuyy/project/studyloop`:
  `docker compose up -d --build web` rebuilt the image and recreated
  `studyloop-web-1`; `make smoke` passed (`API live`, `API ready`, `Web page...
  healthy stack status`); the live page at <http://127.0.0.1:3100> matches
  `docs/screenshot-m0.jpg`.

## Known limitations / open

- **Light only.** The paper metaphor is deliberately light; no dark theme in
  M0. If added later, derive an ink-paper dark set from the same six Wada colors
  and re-measure every pair; do not simply invert.
- **System font variance.** The display serif stack falls back differently
  across machines; the seal's `S` is rendered as SVG `<text>` with that stack.
  If pixel-identical branding is needed later, convert the `S` to an outline
  path.
- **M2 screens use existing tokens only.** The new quiz/review/progress/
  assistant surfaces add no palette colors; contrast pairs are the measured M1
  pairs (no new pair was tool-measured for M2-only combinations such as the
  accent mastery fill on `--paper-deep`, which uses the same accent as the
  verified `--accent` on `--paper`/`--card` pairs and is a non-text UI
  indicator). `prefers-reduced-motion` / `prefers-contrast` CSS was extended
  but not visually exercised; the budget/invalid/error assistant badges were
  not live-triggered in the browser (code paths and stamps render from
  `run.status`; unit and integration tests cover backend states).
- **Ask and Assistant threads are client state.** Reloading the workspace
  starts a fresh visible Ask thread; the Assistant's run history and traces
  reload from the API, but the chat transcript itself is not restored from the
  persisted conversation yet. API history exists (M1 limitation retained).
- **Trace "STEPS" counts model turns.** The trace totals row shows
  `run.step_count` (model turns, e.g. 2) while the step list renders every
  recorded step (model + tool + final, e.g. 4). Both are literal; a follow-up
  could label the total "model steps" or count all step records. Agent-note
  inline markers now resolve to `S#` chips (fixed after E2E); evidence chunks
  without a resolved citation still show short chunk IDs.
- **Form controls** (textarea, select, file input, buttons) use the same tokens
  but have only been visually checked in Chrome/Chromium on Linux; Safari and
  Firefox behavior (especially file-input styling) is unverified.
- The 1933–34 printed swatches were not physically inspected; hex values are
  wscolors.com's digital readings.
