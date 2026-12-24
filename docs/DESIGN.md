# Design: Seal & Paper

Visual direction for StudyLoop's UI. Read this before adding screens, components,
or colors; the tokens and rules here are the baseline for every current screen.
This file records the palette source, the reasoning, and what was verified.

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
4. **Stamps, not pills.** Statuses and counters are rectangular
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
  paper-colored) + serif wordmark. The signed-in right side groups the
  `Library` / `Observability` nav links, the mono `Signed in` note, and the
  outlined `Sign out` button (session controls are hidden when auth is off).
  There is no milestone stamp in the UI; technical stage names live only in
  documentation and evaluation reports.
- **Hero:** carmine rule + mono eyebrow; serif display with italic carmine
  second line; lede capped at 56ch in the compact hero.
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

- **Library:** same masthead/hero language, compact (`hero-compact`, no
  milestone stamp); two-column grid of flat sheets: "New Notebook"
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
  healthy/ready/cited; Hay's Russet = warning / insufficient evidence /
  degraded; red = error; ink = neutral (`Local provider`, `Agent`, counters).
  Stamps never rely on color alone: each carries a word.
- **Error panel:** `ApiErrorPanel` uses the red soft tint + red left rule +
  `error-panel-message`; actions offer retry/back. It uses the server's safe
  `detail` text, never stack traces or secrets.
- **Provider disclosure:** the keyless local provider is named in plain
  language, not as a development placeholder. The library hero carries a
  neutral ink stamp `LOCAL PROVIDER` with the line `Local extractive provider ·
  citations validated`; the workspace header shows the same neutral stamp; the
  note above the chat reads `Local provider (no API key): extractive answers;
  citations are still validated.` Provider stamps use the neutral ink tone for
  both the local and a live provider; model identifiers remain technical
  metadata, not labels.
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
  masthead carries no milestone stamp; home hero copy names the full loop
  ("THE GROUNDED STUDY LOOP") including the provenance promise ("never invents
  ratings or attempts").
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

### M3 additions (trust & observability)

Scope: `web/**` only. Extends "Seal & Paper" with **no new palette colors (0 new
hex values), no gradients, shadows, glass, or webfonts**. M3 CSS is one
commented section in `web/app/globals.css` ("M3 · Trust & observability",
lines ~3333–3842, after the M2 section) reusing existing tokens (`--ink`,
`--ink-soft`, `--muted`, `--paper`, `--paper-deep`, `--card`, `--line`,
`--line-strong`, `--accent`, `--red`, `--red-soft`, `--ok`, `--ok-soft`,
`--ok-line`, `--amber`, `--amber-soft`, `--warn-line`, `--focus`,
`--serif`/`--sans`/`--mono`, `--radius`, `--stamp-radius`).

- **Masthead (signed in / signed out):** `.topbar-right` groups nav + session
  controls. `.topnav` holds `Library` and `Observability` links (`.topnav-link`,
  accent underline + `aria-current="page"` for the active one);
  `.session-controls` shows the mono note `Signed in` and a `.logout-form`
  with the ink-outlined `Sign out` button. On an auth-disabled stack the
  session controls are hidden, leaving the nav links. No milestone stamp is
  rendered anywhere in the header.
- **Sign-in page (`/login`):** paper/ink masthead + compact hero
  (`.login-hero`, `.login-panel`, `.login-form`), a flat `--card` sheet with a
  carmine left rule, one password field (`name="access_code"`, `id="access-code"`,
  `autocomplete="current-password"`, `.field`), an inline hint telling the
  learner the code is set by the operator and to ask them for it (the page
  never names the operator env var or echoes the literal default code — the
  README demo section documents both — and nothing is logged), hidden `next`
  (safe internal path only), primary `Open the library`
  button (`Checking code…` while pending), and `FormNotice` / `role="alert"`
  error copy for wrong-code, rate-limited, and auth-disabled states.
  `.login-notes` is a small Ivory Buff `.panel-note` list (local-first, browser
  session cookie, sign-in rate-limited); `.login-next-note` names the page the
  learner was heading to when a safe `next` is present.
- **Observability (`/observability`):** `.obs-stack` page column;
  `.window-tabs` / `.window-tab` segmented window switch (24 hours / 3 days /
  7 days; URL `?hours=24|72|168`), mono labels. Top tiles reuse `.stat-grid` / `.stat-card` /
  `.stat-label` / `.stat-value` / `.stat-note` (Today against limits,
  requests/errors/latency, agent runs, provider calls). "Today against limits"
  uses `.obs-meter` + `.obs-meter-fill` (`role="meter"`,
  `aria-valuenow/min/max` + `aria-valuetext`; fill is `--ok` under 80%, `--amber` at 80–99%,
  `--red` at/over the cap) and `.obs-limit-list` / `.obs-limit` for daily
  request limit, daily token limit, spend cap, and per-minute rate limits.
  Cost/spend is shown as **`cost unavailable — no price table`** whenever
  `cost_available` is false (never an invented zero); the spend-cap note reads
  "no price table is configured, so spend cannot be measured or checked".
  Provider usage, recent errors, recent runs, and recent retrievals are flat
  `.panel` sheets in `.obs-two-col` (two columns ≥ 900px, stacked below).
  Recent runs/retrievals render `.obs-list` / `.obs-item` rows with status
  stamps (reusing `.stamp-*`), model/result-kind tags, timestamps, short ids
  (`.obs-code`), run links only when `notebook_id` is present (`.obs-link` →
  `/notebooks/<id>?tab=assistant&run=<id>`), and short query previews
  (`.obs-message`, truncated with a `title` attribute). Empty states are
  honest copy: no requests/runs/retrievals/errors yet, and errors/retrievals are
  only recorded when enabled on the API (error rows are 5xx server errors only;
  4xx/429 such as wrong-code 401s and rate limits are answered in the moment
  and never become error rows, so a clean dashboard shows the honest empty
  state). `.obs-boundaries` and `.obs-privacy`
  state the limits: aggregate counts + short query previews, no prompts,
  tokens, secrets, or access codes; no price table → cost unavailable.
  `.obs-item-tags` wraps at 390px; long model names/ids break inside the row;
  the page passes only `hours=24|72|168` (24 hours / 3 days / 7 days).
- **Auth-aware guard:** `web/lib/auth-shared.ts` holds the pure constants and
  helpers (`SESSION_COOKIE_NAME = "studyloop_session"`, `LOGIN_PATH = "/login"`,
  `safeNextPath` rejecting external/loop paths); `web/lib/auth.ts` (server-only)
  reads the cookie (`HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` only when
  `COOKIE_SECURE=true`), calls `/api/auth/session`, and `requireSession(nextPath)`
  redirects to `/login?next=` only when `auth.enabled` is true and the session
  is not authenticated; the login/logout server actions set/clear the cookie and
  redirect. `web/proxy.ts` (Next 16 proxy) applies the same check before
  rendering so protected routes answer with a real HTTP 307 — with a route-level
  `loading.tsx`, a page `redirect()` streams as 200 + meta refresh — and fails
  open on API errors so the page renders its own error panel instead of a
  redirect loop. The proxy never logs the token or Authorization header.
- **Loading / error / not-found:** `app/loading.tsx` and
  `app/notebooks/[id]/loading.tsx` render `.loading-panel` (flat sheet,
  `.loading-bar` with a quiet ink pulse animated on `transform`/`opacity` only,
  `.loading-note`; disabled under `prefers-reduced-motion`), `role="status"` +
  `aria-live="polite"`. `app/error.tsx` and `app/notebooks/[id]/error.tsx` are
  client boundaries rendering the M1 `error-panel` language
  (`.error-panel-message`, `.error-panel-actions`, Retry / Back to library)
  using only the safe message/digest; `app/global-error.tsx` is a minimal
  self-contained fallback. `not-found.tsx` pages are auth-aware and link back
  to the library.
- **Security headers** (`next.config.ts` `headers()`, applied to every route):
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: strict-origin-when-cross-origin`,
  `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()`,
  `Cross-Origin-Opener-Policy: same-origin`, `X-DNS-Prefetch-Control: off`;
  `poweredByHeader: false`. Dynamic authenticated pages additionally answered
  with `Cache-Control: private, no-cache, no-store, max-age=0, must-revalidate`.
  No CSP and no HSTS yet (see M3 limitations).
- **Responsive:** login sheet collapses to one column at 640px; observability
  panels go one column at 900px and limits list stacks at 460px; masthead nav
  wraps at 600px and session controls stack at 420px; run tags wrap. Verified
  at 390×844: no horizontal page overflow.

### Full-bleed layout and label cleanup (2026-12-24)

Scope: `web/**` only, plus the web container healthcheck. No new palette colors
(0 new hex values), no gradients, shadows, glass, or webfonts. This pass makes
the whole application use the browser width, and removes development-stage
labels from the UI so the product reads as one finished app rather than a
milestone demo.

- **Labels removed or renamed:** the masthead no longer renders a milestone
  stamp (`M1 · …` / `M2 · …` / `M3 · …` are gone from every page, the login
  eyebrow, and the observability badge); provider stamps now read
  `LOCAL PROVIDER` in the neutral ink tone (workbook, library hero, workspace
  header) with the hero line `Local extractive provider · citations validated`
  and the chat note `Local provider (no API key): extractive answers; citations
  are still validated.` A live provider keeps the same neutral `provider.name`
  stamp with `Live model: …`. Model identifiers (`demo-extractive-v1`,
  `demo-hash-v1`) and the technical prompt version (`m2-agent-v1`) remain in
  observability/trace metadata as data, not labels. The masthead session note
  reads `Signed in` without repeating the provider subject.
- **Full-bleed page frame:** `.page` is a flex column of width `100%` (no
  `max-width: 1080px` cap), with fluid gutters `clamp(18px, 2.4vw, 48px)` and
  `min-height: 100dvh`; `main` grows so the footer stays at the bottom of the
  viewport. `.panel` padding is fluid `clamp(20px, 1.9vw, 30px)`. Measured page
  content width: 1219px at 1280px viewport, 1828px at 1920px.
- **Home hero:** `.home-hero` is a two-column grid (`minmax(0, 1.15fr)
  minmax(320px, 0.85fr)`, align end) with the title on the left and the lede +
  provider line on the right; title `clamp(2.3rem, 4.4vw, 4.8rem)`. The
  notebooks sheet takes the remaining width; at ≥ 1400px notebook rows become a
  flat card grid (`repeat(auto-fill, minmax(420px, 1fr))`) so a single notebook
  fills its card with the readiness stamp and `Open notebook →` pinned to the
  bottom.
- **Workspace:** header and tabs span the full width; `.workspace-grid` is
  `minmax(320px, 0.85fr) minmax(0, 1.85fr)`, `.study-grid` matches,
  `.review-grid` is `minmax(320px, 0.85fr) minmax(0, 1.6fr)`, and
  `.assistant-grid` is `minmax(0, 1.55fr) minmax(300px, 0.72fr)`. Answer bodies
  cap at `88ch` for readability; forms, quiz options, and trace JSON grow with
  the sheet instead of leaving a wider paper margin; the review sheet no longer
  leaves empty card rows once the deck is caught up.
- **Login:** `.login-layout` is `minmax(0, 1.12fr) minmax(340px, 520px)`
  (single column ≤ 900px). `.page > main:has(> .login-layout)` is a flex column
  and `.login-layout` grows to fill it, so the form sits optically centered at
  desktop heights (panel top ≈ 300px at 1920×1080; page exactly 800/900/1080px
  tall at 1280/1440/1920 viewports). Hero `h1 clamp(2.5rem, 4.8vw, 5rem)`.
- **Observability:** `.obs-stack`, `.obs-two-col`, and the stat grids use the
  same fluid gaps and auto-fit tiles (≥ 170px per tile), so the 5-tile limits
  row and 8-tile assistant row fit without scrolling horizontally; the hero
  and panels fill the width.
- **Typography at large screens:** at ≥ 1800px `.panel h2` steps to 1.32rem
  and `.workspace-meta` to 0.9rem so headings stay proportional to the wider
  sheets.
- **Mobile:** 16px form controls at ≤ 600px prevent iOS focus zoom; mobile
  gutters are 16px at ≤ 460px; all grids collapse to one column. Verified at
  390×844: `scrollWidth === 390` on login, home, workspace (Library / Quizzes /
  Review / Progress / Assistant), observability, assistant trace, and not-found.
- **Healthcheck:** the web container healthcheck now probes `GET /healthz`
  (`web/app/healthz/route.ts`, `force-dynamic`, `no-store`, `ok\n`), not `/`.
  Probing `/` from the healthcheck caused a redirect to `/login` whose SSR
  called `/api/auth/session` every 5s (~36 req/min), which inflated the
  observability request counter and consumed the general rate-limit bucket.
  `/healthz` is intentionally outside `web/proxy.ts`'s matcher and sends no
  API request.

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
- M3 (2026-12-23): `pnpm typecheck` clean and `pnpm build` pass (Next.js
  16.5.3; `ƒ Proxy (Middleware)` in the route table). Live Compose stack at
  <http://127.0.0.1:3100>: unauthenticated `GET /` → 307
  `/login?next=%2F`, `GET /observability` → 307 `/login?next=%2Fobservability`,
  `GET /notebooks/<id>` → 307 with `?tab=` preserved in `next`, `GET /login` →
  200, and the literal demo access code does not appear in the login HTML.
  API auth contract checked directly: login with the demo code returns a
  session token, `/api/meta` reports `auth.enabled: true`, and
  `/api/observability/summary` answers 401 without a bearer token. A local
  Playwright harness (not committed) drove the live stack on a clean seeded
  notebook and finished **155 passed / 0 failed**: raw 307 guards
  for `/`, `/observability` (including `?hours=168`) and
  `/notebooks/<id>?tab=quiz` with `next` preserved; browser sign-in (wrong code
  then correct code, `next` honoured, three logins over >60 s); `HttpOnly`,
  `SameSite=Lax`, `Path=/`, non-`Secure` over HTTP cookie; signed-in home,
  workspace (5 tabs, 3 sources), seeded progress (5 due / 5 cards / 1 quiz /
  3 attempts / 67%); review Good (5 → 4 due); quiz Q1 correct (`Score 1.00`,
  feedback contrast checked after transitions settle); grounded Library Ask
  (2 citations) and assistant run (grounded answer, 4 trace steps, run history
  1 → 2, run link); observability populated by that traffic (5 provider calls
  / 2,829 tokens / 1 retrieval / 2 agent runs, 0 errors, honest empty errors
  slice and `cost unavailable — no price table` wording, 24 hours / 3 days /
  7 days windows and 24-hour fallback); 390×844 with no horizontal overflow on
  login, home, observability, workspace library, progress, and assistant;
  WCAG AA contrast scans on login, home, workspace, progress, graded quiz
  feedback, assistant, observability, and mobile views; sign-out (cookie
  cleared), post-logout `next` re-login, stale-cookie redirect to `/login`,
  signed-out not-found page without session controls, real 404 for `/nope` and
  the documented soft 404 for an unknown notebook. Console/network audit: no
  warnings, page errors, or 5xx; the only console message is the expected
  404-document notice from the intentional `/nope` navigation; the only
  aborted requests are benign RSC prefetches and the three successful
  server-action redirect POSTs (`/login`, `/login?next=…`, `/observability`).
  Harness notes: contrast scans wait for CSS transitions to settle (the quiz
  "Next question" button is mid-blend at t+0, 15.7:1 once settled); the
  scripted run pauses 62 s before its post-logout re-login because the general
  per-IP bucket (`180/min`) is consumed by SSR auth checks from the web
  container. Screenshots on the clean seed (2026-12-24 00:28–00:29, no codes
  or tokens): `docs/screenshot-m3-login.jpg`,
  `docs/screenshot-m3-library.jpg`, `docs/screenshot-m3-workspace.jpg`,
  `docs/screenshot-m3-progress.jpg`, `docs/screenshot-m3-quiz.jpg`,
  `docs/screenshot-m3-assistant.jpg`,
  `docs/screenshot-m3-observability.jpg`, `docs/screenshot-m3-mobile.jpg`,
  `docs/screenshot-m3-mobile-workspace.jpg`, plus the bonus
  `docs/screenshot-m3-not-found.jpg`. Web image rebuilds took 32 s and 28 s
  wall (Next build ~18 s); `pnpm typecheck` and `pnpm build` pass after the
  final copy fixes.
- Final Compose check from `/home/sekuyy/project/studyloop`:
  `docker compose up -d --build web` rebuilt the image and recreated
  `studyloop-web-1`; `make smoke` passed (`API live`, `API ready`, `Web page...
  healthy stack status`); the live page at <http://127.0.0.1:3100> matches
  `docs/screenshot-m0.jpg`.
- Full-bleed and label-cleanup pass (2026-12-24, WIB): `pnpm typecheck` clean
  and web image rebuilt; live stack at <http://127.0.0.1:3100> driven by a
  local Playwright capture harness (not committed) on a fresh seed after
  truncating `request_events`, `provider_calls`, and `notebooks` and restarting
  the API. It logged in with one wrong code then the demo code, asked
  "What is photosynthesis?" in Library Ask, answered quiz Q1 (correct, mastery
  50% → 67%), revealed and rated a flashcard Good (due 5 → 4), opened Progress,
  asked the study assistant a grounded question and opened its run trace,
  opened Observability, signed out, then captured 390×844 mobile login /
  workspace / assistant and the notebook not-found page. Every audited page
  reported `scrollWidth <= innerWidth` at 1280×800, 1440×900, 1920×1080, and
  390×844 (desktop 1920×1080 home fits the viewport exactly at scrollHeight
  1080; login fits 800/900/1080 exactly), the forbidden-label scan
  (`M1|M2|M3`, `Demo provider`, `Signed in · demo`, `milestone`) returned no
  matches except the technical prompt version `m2-agent-v1` in trace metadata,
  and there were no page errors. Direct grid measurements at 1280: login
  `634.56 / 520`, home hero `671.23 / 496.14`, workspace `376.36 / 819.17`,
  observability `597.77 / 597.77`; at 1920 the page content is 1828px wide.
  Login panel top is ~300px at 1920×1080. `GET /healthz` returns 200 `ok`;
  after switching the Compose web healthcheck from `/` to `/healthz`,
  `request_events` stayed at 0 for 25s on an idle signed-in stack (the
  previous `/` probe caused ~36 `/api/auth/session` calls/min). Refreshed
  screenshots: `docs/screenshot-m1-home.jpg`,
  `docs/screenshot-m1-workspace.jpg`, `docs/screenshot-m2-*.jpg` (quiz,
  review, progress, assistant, mobile, mobile-workspace), and
  `docs/screenshot-m3-*.jpg` (login, library, workspace, quiz, progress,
  assistant, observability, mobile, mobile-workspace, not-found); refreshed
  walkthrough `docs/demo-walkthrough.mp4` (58 seconds, h264 1280×800, headless
  Chromium 25fps, carmine cursor dot, wrong-code error then successful sign-in,
  grounded Ask, graded quiz feedback, review rating, progress, assistant
  grounded answer + trace, observability, sign-out; the capture blocks Next.js
  prefetch requests so the recording stays within the per-IP rate budget).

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

### M3 limitations (auth and observability)

- **No Content-Security-Policy or HSTS.** The App Router emits inline
  bootstrap/hydration scripts, so a strict CSP needs per-request nonces; that
  was left out of scope for the single-user local stack. HSTS is not sent
  because the default stack serves plain HTTP on `127.0.0.1`. The other
  headers listed above are applied to every route.
- **Cookie is a bearer token in an HttpOnly cookie.** `studyloop_session` is
  `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` only when
  `COOKIE_SECURE=true` (off for the plain-HTTP local stack). The default
  Compose stack is plain HTTP on `127.0.0.1`; do not expose it publicly without
  TLS + `COOKIE_SECURE=true`. Logout is a stateless no-op server-side
  (`POST /api/auth/logout`); the web app clears its cookie and the token stays
  valid until TTL expiry (rotate `SESSION_SECRET` to invalidate outstanding
  tokens). Login is rate-limited per IP (`RATE_LIMIT_LOGIN_PER_MINUTE`, default
  8/min).
- **Proxy duplicates the session check.** `web/proxy.ts` makes one
  `/api/auth/session` call per protected navigation before rendering so the
  HTTP status is a real 307 (route-level `loading.tsx` otherwise streams 200 +
  meta refresh). It fails open on API/network errors or timeouts (2.5s), and
  the page-level `requireSession` still redirects when it can; the trade-off is
  one extra small request per guarded page view.
  Because each guarded page view also triggers server-side
  `/api/auth/session` checks from the web container, a scripted browser burst
  can exhaust the general per-IP bucket (`180/min`) even though a person never
  comes close: the browser E2E harness sends roughly 195 requests in 17 s and
  pauses 62 s before its post-logout re-login. Normal navigation is unaffected;
  the harness pacing is a test-harness accommodation, not an app requirement.
- **Cost is "unavailable — no price table" by default.** The demo stack ships
  no `PRICE_*` settings, so `/observability` reports `cost unavailable — no
  price table` and cannot measure spend against `spend_cap_usd`; when prices
  are configured the same tiles show estimated USD and a spend meter. No
  number is invented when the table is absent.
- **Only 5xx responses are error rows, and retrieval runs come from grounded
  chat.** `recent_errors` and the `Errors` / `Error rate` counters count
  `status >= 500` only; client responses (wrong access code 401, unauthenticated
  calls, 429 rate limits) are handled in the moment and are not error rows, so
  a clean dashboard shows the honest "No errors recorded in this window" empty
  state. `retrieval_runs` (and therefore `recent_retrievals`) are recorded by
  grounded chat — `POST /api/notebooks/{id}/chat`, the Library tab's Ask panel;
  M2 assistant runs add agent runs and provider usage, not retrieval rows.
  With `OBSERVABILITY_ENABLED=true` and `RETRIEVAL_LOGGING_ENABLED` off, the
  dashboard shows honest "no retrieval runs" empty states rather than rows;
  `recent_runs` and request counters are populated by normal use.
- **Soft 404 on an unknown notebook id.** `/notebooks/<unknown>` renders the
  friendly "Notebook not found" panel, but the HTTP status is 200 rather than
  404: `app/notebooks/[id]/loading.tsx` starts streaming the shell before the
  page's `notFound()` runs (a Next.js streaming status limitation). An unknown
  top-level path such as `/nope` does return a real 404. Fixing the notebook
  soft 404 would mean dropping the route-level loading boundary or adding a
  proxy check; accepted for M3 and documented in README limitations.
- **The login page does not echo the demo access code or name the operator
  variable.** The default code and `DEMO_ACCESS_CODE` are documented in the
  README demo section (and Compose default); `/login` only tells the learner
  the code is set by the operator and to ask them for it. Login is rate-limited,
  so browser E2E reuses one signed-in storage state instead of logging in per
  test.
- **Observability is a server-rendered snapshot.** Window switching reloads
  the page; there is no live polling/auto-refresh and no client chart library
  (meters and counters only, reusing existing tokens). Recent lists are capped
  by the API (`recent_errors` / `recent_runs` / `recent_retrievals` limits).
