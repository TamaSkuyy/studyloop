# Running and sharing the StudyLoop demo

This is the operator guide for the portfolio demo: a local, seeded study
workspace behind one shared access code, with rate limits, daily token/request
caps, an optional USD spend cap, and an operator observability dashboard.
Everything here was verified on localhost; the hosted public URL (TLS reverse
proxy + real secrets) is a deployment step you perform (see
[Public demo deployment](#public-demo-deployment)).

## 1. Three-minute local demo

Prerequisites: Docker Engine/Compose v2+ and `make`. `.env` is optional — the
Compose defaults start the keyless demo provider with the access code
`studyloop-demo` and all limits enabled.

```bash
cp .env.example .env      # optional; edit DEMO_ACCESS_CODE for any shared URL
make demo                 # build + start db/api/web, wait for health, seed
# StudyLoop demo is ready at http://127.0.0.1:3100
# Default access code: studyloop-demo
```

`make demo` runs `docker compose up -d --build`, waits for
`GET /api/health`, then runs `python -m app.seed` inside the `api` container.
The seed is idempotent: re-running it repairs missing demo content and does not
duplicate rows. `make seed SEED_ARGS=--reset` deletes and rebuilds only the
default demo notebook (`Photosynthesis & Respiration`); it never touches other
notebooks.

### Walkthrough

The recorded walkthrough is [`demo-walkthrough.mp4`](demo-walkthrough.mp4)
(58 seconds, 1280×800, headless Chromium against the real local stack with the
keyless local provider; a red cursor dot marks the pointer, and the recording
harness is a local Playwright script that is not committed). It starts from a
clean `make seed` state, so the observability numbers near the end reflect the
actions shown in the video. It follows the same steps: a wrong access code
first (generic error, code never stored), then the correct code; grounded Ask
in the Library tab; quiz Q1 answered with feedback; one card revealed and
rated Good; Progress; a grounded assistant question with its run trace;
Observability; Sign out.

1. **Login** — open <http://127.0.0.1:3100>. You are redirected to `/login`;
   enter the access code (`studyloop-demo` by default). The code is checked by
   the API only and is never stored in the browser; the web app keeps an
   HttpOnly `SameSite=Lax` session cookie. A wrong code returns a generic error
   and repeated attempts are rate-limited. The demo video types a wrong code
   first, then the correct one.
2. **Library** — the seeded notebook is listed with 3 ready sources. The top
   bar shows `Library` / `Observability` nav links, `Signed in`, and
   `Sign out`. The keyless provider is a neutral `LOCAL PROVIDER` stamp, not a
   "demo" placeholder.
3. **Workspace · Library** — open the notebook. Sources are three original
   Markdown notes (photosynthesis, cellular respiration, study techniques), all
   chunked and ready. The Library tab keeps the grounded Ask flow.
4. **Quizzes** — open the seeded 5-question quiz (`Photosynthesis check`) to
   see each question, its evidence, and the submitted answer feedback, or
   generate a new quiz from the sources. Every submitted answer records an
   attempt and updates concept mastery.
5. **Review** — 5 flashcards are due. Reveal a card and rate your recall
   (`Again` / `Hard` / `Good` / `Easy`). Ratings schedule FSRS only; they never
   change mastery.
6. **Progress** — due/total cards, quiz/attempt counts, accuracy, concept
   mastery with a change history, recent attempts, and the cited study note
   with `S1`-style source chips.
7. **Assistant** — ask a grounded question or give a study instruction. The
   seeded notebook contains one completed study action (a cited note). Ask
   something answerable (for example "What is photosynthesis?") to see a
   `grounded_answer` with `C#` citations and the run trace: steps, tool calls,
   arguments, bounded results, tokens, latency, and cost (`cost unavailable — no
   price table` unless token prices are configured). Ask a question the
   sources cannot support to see an honest `insufficient_evidence` refusal.
8. **Observability** — the operator view: today's provider calls and tokens
   against the daily caps, the configured per-minute and daily limits, spend
   cap state, 24h/3d/7d request counts, errors and latency, provider usage and
   estimated cost, study-agent run outcomes, recent errors (route + code only),
   recent runs, and recent retrieval previews. Open it after using the workspace
   so the panels show your activity.
9. **Sign out** — clears the browser cookie. Direct links to a notebook or the
   dashboard redirect to `/login?next=…`; the API rejects requests without a
   valid bearer token with `401`.

### What the seed creates

All content is original and deterministic (no provider key required):

- Notebook `Photosynthesis & Respiration` with three Markdown sources
  (`Photosynthesis notes`, `Cellular respiration notes`, `Study techniques
  notes`; 19 chunks total).
- One quiz `Photosynthesis check` with 5 questions; 3 recorded attempts
  (67% accuracy; two concepts at 50% and 100%, one at 0%).
- 5 flashcards, all due, with zero reviews (ratings are always learner-owned).
- One grounded study note citing four stored chunks and one completed
  `study_action` agent run with a persisted step/tool-call trace.
- The daily caps count only real provider-call rows in `provider_calls`, so the
  seed itself does not consume the demo's daily budget.

## 2. Configuration

All M3 settings are environment variables (Compose passes them to `api`; see
`.env.example`). Defaults in parentheses are what Compose uses when the variable
is unset.

| Variable | Purpose |
| --- | --- |
| `AUTH_ENABLED` (`true`) | Require the access code for all non-public API routes and web pages. Set `false` only for an open local-only stack. |
| `DEMO_ACCESS_CODE` (`studyloop-demo`) | The shared access code. **Change for any shared URL.** Never sent to the browser, logged, or traced. |
| `SESSION_SECRET` (derived from the code) | HMAC signing key for bearer tokens. Set a long random value for a public demo; when empty it is derived from `DEMO_ACCESS_CODE`, so changing the code invalidates old sessions. Changing the secret also invalidates all existing sessions. |
| `SESSION_TTL_SECONDS` (`86400`) | Token and cookie lifetime (24 hours). |
| `COOKIE_SECURE` (`false`) | Set `true` when serving over HTTPS so the cookie carries `Secure`. Keep `false` for plain `http://127.0.0.1`. |
| `TRUST_PROXY_HEADERS` (`true`) | Trust the first `X-Forwarded-For` hop for client-IP rate limiting. Keep `true` only when a trusted reverse proxy is in front; set `false` if clients reach the API directly. |
| `RATE_LIMIT_ENABLED` (`true`) | Master switch for sliding-window limits and daily caps (auth is independent). Compose defaults to `true`; tests/offline runs disable it. |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` (`180`) | General per-IP API budget (all `/api/*` except health, including login and heavy routes). |
| `RATE_LIMIT_HEAVY_PER_MINUTE` (`30`) | Per-IP budget for provider-calling routes: source ingest, grounded chat, quiz/flashcard generation, grading, agent chat. |
| `RATE_LIMIT_LOGIN_PER_MINUTE` (`8`) | Per-IP budget for `POST /api/auth/login`. |
| `DAILY_REQUEST_LIMIT` (`300`) | Provider-calling requests per UTC day across the whole demo. |
| `DAILY_TOKEN_LIMIT` (`250000`) | Provider input + output tokens per UTC day. |
| `SPEND_CAP_USD` (`1.0`) | Daily estimated USD cap. Enforced only when a price table is configured (below); `0` disables the USD cap, not the token/request caps. |
| `PRICE_INPUT_USD_PER_1M` / `PRICE_OUTPUT_USD_PER_1M` (`0`) | Optional token prices (USD per 1M tokens). When both are zero, cost is reported as unavailable (`null`) instead of a misleading `$0`. |
| `OBSERVABILITY_ENABLED` (`true`) | Enables `/observability` and `GET /api/observability/summary`; when `false`, the API returns `404`. |
| `LOG_JSON` (`true` in Compose) | Emit one JSON line per request (`http_request`) and per unexpected error (`app_error`) to stdout; secrets are redacted. |
| `LOG_LEVEL` (`INFO`) | Root log level for the API. |
| `SECRET_REDACTION_TERMS` (empty) | Extra comma-separated literal values to redact from logs, traces, tool arguments, notes, and error messages; provider keys are always redacted. |
| `API_BIND` / `WEB_BIND` (`127.0.0.1`) | Host bind addresses. Keep both on loopback; put a TLS reverse proxy in front of `web` for a public demo. |
| `API_PORT` (`8100`), `WEB_PORT` (`3100`), `POSTGRES_PORT` (`5433`) | Host ports. |

The API routes and web pages use the same session: the web server sends
`Authorization: Bearer <token>` from the cookie to the API; the API never reads
the cookie. `GET /api/auth/session` reports whether the caller is signed in;
`POST /api/auth/logout` is a stateless no-op and the web app clears the cookie
(use **Sign out** in the header; clearing cookies manually also works).

## 3. Limits and failure semantics

- **Per-IP sliding windows** are kept in process memory for the general, heavy,
  and login buckets. They are cheap and do not need infrastructure, but they are
  **per API worker**: run one worker (the Compose image does). Every limited
  response carries `Retry-After`; the API returns JSON `429` with code
  `rate_limited` (login attempts get the same status without revealing whether
  a code was close). In the local direct-to-web stack (no reverse proxy) there
  is no incoming `X-Forwarded-For`, so server-rendered API calls reach the API
  from the `web` container address and all share one general bucket; a rapid
  scripted browser session (many page loads per minute, plus Next.js prefetch)
  can hit the default 180/min general limit even though the UI behaves
  correctly. Raise `RATE_LIMIT_REQUESTS_PER_MINUTE` for automated demos or
  restart the API to clear in-memory windows. Behind a TLS reverse proxy the
  web tier forwards the client `X-Forwarded-For`, so limits follow the real
  client (`TRUST_PROXY_HEADERS=true`).
- **Daily caps** are enforced for provider-calling ("heavy") routes and are
  calculated from the `provider_calls` ledger for the current UTC day. Request
  and token caps are always enforced; the USD cap applies only when prices are
  configured. The check is **fail-closed**: if the ledger cannot be read, heavy
  routes return `503` rather than allowing unmetered provider calls.
- **Caps reset at UTC midnight** (the dashboard says "UTC day"). To reset a
  local demo's caps sooner, truncate `provider_calls` (and optionally
  `request_events`) in the Compose database and reload the dashboard; this also
  clears that day's provider usage totals.
- **Metering** wraps the existing provider adapter, so demo and live provider
  calls are recorded the same way in `provider_calls` with token counts,
  latency, endpoint, model, outcome, and the request/notebook correlation when
  available. Raw prompts, access codes, session tokens, provider keys, and
  request bodies are not stored in `request_events` or `provider_calls`.
- **Errors** are rendered as JSON with a stable code; `500` bodies never include
  tracebacks or secrets. `request_events` counts 5xx responses as errors (4xx is
  counted separately in requests), and recent errors are listed by route and
  code only.
- **Observability history**: rows accumulate in Postgres. M3 adds no automatic
  retention job; truncate `request_events` / `provider_calls` by hand (or add a
  small job) if a long-running demo needs trimming. Writes are best-effort and
  never break the user request.

## 4. Observability

- **Web**: `/observability` (same session as the workspace; `24h`, `3d`, `7d`
  tabs map to `?hours=24|72|168`). It is an operator view: there are no
  per-user roles in the single-user demo.
- **JSON**: `GET /api/observability/summary?hours=24` (bearer token or web
  session; `hours` clamped to 1..168; `404` when disabled). The summary contains
  windowed requests/errors/latency, provider usage and cost availability,
  agent-run outcomes and token/latency totals, retrieval counts and previews,
  recent runs, today's ledger totals (`provider_calls`, tokens, estimated USD),
  configured limits, and provider metadata.
- **Logs**: `docker compose logs -f api` emits JSON `http_request` and
  `app_error` lines with request id, route template, status, latency, and
  sanitized details. Access codes, bearer tokens, and provider keys never appear.
- **SQL** (Compose database, for example
  `docker compose exec db psql -U studyloop -d studyloop`):
  - `SELECT created_at, method, route, status, latency_ms FROM request_events ORDER BY created_at DESC LIMIT 20;`
  - `SELECT created_at, provider, endpoint, model, input_tokens, output_tokens, estimated_cost_usd, outcome FROM provider_calls ORDER BY created_at DESC LIMIT 20;`
  - `SELECT id, status, result_kind, step_count, tool_call_count, input_tokens, output_tokens, cost_usd FROM agent_runs ORDER BY started_at DESC LIMIT 10;`

Note that `provider_calls.estimated_cost_usd` is `NULL` when no prices are
configured; the UI shows "cost unavailable — no price table" rather than `$0`.

## 5. Public demo deployment

This is a recipe for a single small VM (or any Docker host). It assumes you
own a domain and can terminate TLS.

1. **Pick secrets.** Never ship the defaults on a public URL:
   - `DEMO_ACCESS_CODE`: a random human-shareable code (for example
     `openssl rand -hex 6` or a short passphrase);
   - `SESSION_SECRET`: `openssl rand -hex 32`;
   - `POSTGRES_PASSWORD`: a new database password (also update `DATABASE_URL`
     derivation via Compose env as usual);
   - optionally a real provider key with prices and a tight `SPEND_CAP_USD`,
     or keep the keyless demo provider (recommended for a public portfolio
     demo, since it has no per-request cost).
2. **Set the `.env` for the public surface**:
   ```dotenv
   AUTH_ENABLED=true
   DEMO_ACCESS_CODE=<your code>
   SESSION_SECRET=<32-byte random hex>
   COOKIE_SECURE=true
   TRUST_PROXY_HEADERS=true
   WEB_BIND=127.0.0.1
   API_BIND=127.0.0.1
   POSTGRES_PASSWORD=<new password>
   SPEND_CAP_USD=1.0
   # optional if using a real provider:
   # PRICE_INPUT_USD_PER_1M=<your input price>
   # PRICE_OUTPUT_USD_PER_1M=<your output price>
   ```
   If you lower the limits, start from the defaults in `.env.example`. Keep the
   API on loopback: the browser should only ever talk to the web origin.
3. **Put a TLS reverse proxy in front of `web`.** For example Caddy:
   ```
   demo.example.com {
       reverse_proxy 127.0.0.1:3100
   }
   ```
   Caddy obtains a certificate and sets `X-Forwarded-For` / `X-Forwarded-Proto`
   automatically. If you use nginx, set
   `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` and
   `X-Forwarded-Proto $scheme;`, and forward to `http://127.0.0.1:3100`. The web
   app forwards a sanitized client IP to the API so per-IP limits follow the
   real client, not the proxy.
4. **Start and seed**:
   ```bash
   make demo
   ```
   The demo is at `https://demo.example.com`; sign in with your access code.
5. **Operate it:**
   - watch `/observability` and `docker compose logs -f api`;
   - reset the shared notebook between sessions with
     `make seed SEED_ARGS=--reset`;
   - change `DEMO_ACCESS_CODE` or `SESSION_SECRET` and recreate the `api`
     container (`docker compose up -d api`) to invalidate sessions;
   - treat the database as the only durable state: back up the `pgdata` volume
     if you care about the demo history; `docker compose down -v` deletes it.
6. **What a public demo does not give you:** per-user accounts or isolation
   (everyone shares one access code and one library), a CSRF token (the session
   is `SameSite=Lax`, the API requires the `Authorization` header, and
   state-changing web calls are server actions on the same origin), an external
   tracing/metrics stack (Postgres rows + JSON logs + the dashboard), or
   horizontal scaling of the API (rate limits are per process; the daily ledger
   is shared in Postgres). Those are explicit non-goals for the single-user
   local-first demo — see `docs/ARCHITECTURE.md` AD-018 and the M3 limitations
   in `README.md`.

## 6. Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| `make demo` prints "StudyLoop demo is ready" but login fails | Check the code you typed against `DEMO_ACCESS_CODE`; after changing `.env`, recreate the stack with `make demo` (or `docker compose up -d`) so the `api` container receives the new value. |
| Login returns 429 | The login bucket is 8 attempts per minute per IP. Wait 60 seconds and retry; the error tells you the wait time. |
| Session ends right after login / redirect loop | A stale cookie from a previous `SESSION_SECRET`/access code, or `COOKIE_SECURE=true` on plain HTTP. Clear the site's cookies; set `COOKIE_SECURE=false` for local HTTP and `true` only behind TLS. |
| 401 after changing the access code | Tokens are signed with the session secret (derived from the code unless `SESSION_SECRET` is set); old sessions are intentionally invalidated. Sign in again. |
| Heavy action returns 429 or 503 with a "daily" message | Daily request/token/spend cap reached (resets at UTC midnight), or the ledger could not be read (503 fail-closed — check `docker compose ps` and API logs). Wait for the reset or truncate the ledger for a local reset. |
| `/observability` returns 404 | `OBSERVABILITY_ENABLED=false`. Set it to `true` and recreate the API container. |
| Provider usage shows "cost unavailable — no price table" | Expected with default `PRICE_* = 0`. Set both price variables if you use a real provider and want USD estimates and the spend cap. |
| `make seed` fails or seeds nothing | The API must be healthy first (`make demo` waits for it). Check `docker compose ps` and `docker compose logs api`; run `make seed` again (idempotent) or `make seed SEED_ARGS=--reset`. |
| `make smoke` fails after changing the access code | `scripts/smoke.sh` reads `DEMO_ACCESS_CODE` from its own environment, not from `.env`. Run `DEMO_ACCESS_CODE=<your code> make smoke` (or export it). |
| `make eval-m2` gets 401/429 | It signs in with `STUDYLOOP_ACCESS_CODE` (falling back to `DEMO_ACCESS_CODE`, then `studyloop-demo`). Run `STUDYLOOP_ACCESS_CODE=<code> make eval-m2`, or set `AUTH_ENABLED=false` / `RATE_LIMIT_ENABLED=false` for that test run. |
| Observability shows 0 provider calls while the workspace works | Provider calls are only recorded when they go through the metered adapter (all grounded chat, generation, grading, and agent calls do). An unseed-only stack has none; use the workspace or the assistant once and refresh. |
| A request returns `{"detail": ...}` instead of a success shape | Check the status code; `401` = missing/expired session, `422` = validation, `429` = rate limit, `503` = ledger unavailable. The web UI maps the common cases to friendly copy. |
| Web container unhealthy | The web healthcheck probes `GET /healthz` (returns `ok`, makes no API call). Check `docker compose logs web`; if the Next.js build failed, rebuild with `docker compose up -d --build web`. |

## 7. Re-verifying the demo claims

Run these from the repo root (the stack does not need to be public; `api` and
`db` are enough for the DB-backed checks):

```bash
make check                # ruff, typecheck, 485 offline tests, eval-fast
make test-integration     # DB-backed pytest against Compose Postgres
make eval-m2              # M2 harness against the live API (demo, scripted invariants)
make eval-ablation        # offline M3 ablation table -> evals/reports/m3-ablation.json
make web-build            # production Next.js build
make smoke                # live stack: health, meta, auth, seed, guard checks
```

Live-provider baselines, the E2 embedding-model comparison, a human citation /
groundedness audit, and grading-agreement numbers remain open because no provider
key/model was available in this environment; [`docs/EVALUATION.md`](EVALUATION.md)
§8 gives the exact commands and report fields to fill in once a key is
available.
