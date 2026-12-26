# Twiggy Genie

Order food from any AI assistant over MCP — built for India AI Open, Round 2 (AI Engineer · Build).

> **Live URL:** **https://twiggy-genie-ct7w.onrender.com** (Render Free Web Service + Neon Postgres)
>
> **Current status:** **All mandatory items (M1–M6 + G1) live and verified** on https://twiggy-genie-ct7w.onrender.com (end-to-end live check passed: `/health`, demo login, `POST /api/eval/token`, unauthenticated `/mcp` `401`, exact 8 MCP tools, guardrails, full order lifecycle, and live Gemini chat turn). Local suite: **15/15** pytest tests passing; **30-intent M6 eval** documented honestly below.

## Stack

- **Backend:** Python + FastAPI + SQLAlchemy 2.x (`pg8000` pure-Python driver for Neon Postgres; SQLite for local dev)
- **MCP Server:** Official **`mcp` Python SDK (`>=2.0.0`, `MCPServer`)**, remote Streamable HTTP (`stateless_http=True`, `json_response=True`) at **`/mcp`**, per-user `Authorization: Bearer <token>`
- **Auth:** stdlib `hashlib.scrypt` password hashing + SHA-256-hashed opaque bearer tokens stored in `api_tokens`
- **Genie Agent (M4 + G1):** Plain-Python tool-calling loop over the exact same 8 MCP tool functions, OpenAI-compatible HTTP endpoint (works with **Gemini**, **Groq**, or **OpenRouter** via env var) + SSE streaming
- **Frontend:** Clean zero-build ES-module SPA (`frontend/index.html`, `styles.css`, `app.js`) served directly from FastAPI (**1 single URL**, zero CORS, strict `textContent` rendering)
- **Hosting (Phase 8):** Render Free Web Service + Neon Postgres (no 30-day DB expiry)

## Local Setup

```powershell
# 1. Activate venv & install dependencies
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Configure environment (add LLM_API_KEY to enable Genie Chat & M6 evals)
Copy-Item .env.example .env

# 3. Start the server (auto-creates tables & idempotently seeds R001-R120, D0001-D3000)
uvicorn backend.main:app --reload
```

Open `http://127.0.0.1:8000` (Swagger API docs: `http://127.0.0.1:8000/docs`).

### Run Tests (15/15 Passing)

```powershell
python -m pytest -v
```

Verified locally: **15 passed in 6.10s** (`tests/test_core.py` + `tests/test_mcp_and_agent.py`):
- Seed exactness (`R001`–`R120`, `D0001`–`D3000`) & idempotency
- Signup, duplicate email, login, profile CRUD, logout revocation, `POST /api/eval/token`, strict per-user isolation
- Closed restaurant blocking (`R013`), diet enforcement (`jain`, `veg`, `eggetarian`, `nonveg`), allergen blocking (including `egg` on `nonveg` dishes)
- Confirmation ID rules (unknown, expired, reused, wrong-user, cart-changed) & `total > ₹2,000` re-confirmation
- Order lifecycle simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) & cancel rules
- `/mcp` Bearer auth enforcement (HTTP `401`, zero 307 redirect on `/mcp` and `/mcp/`), MCP `initialize` + `tools/list` (exact 8 tools with typed `inputSchema`), end-to-end `tools/call` across all 8 tools including swap (`replace_dish_id`) and guardrails
- Genie SSE streaming loop (`status → tool_call → tool_result → cart → token → done`) with mocked LLM + `llm_not_configured` check + eval checker violation detection

## Test Logins

| Account | Email | Password | Profile |
| --- | --- | --- | --- |
| Public demo diner | `demo@twiggy.app` | `DemoUser123!` | Bengaluru · `veg` · blocks `peanut` · budget ₹500 |

## Getting a Test Token & Connecting to `/mcp`

`POST /api/eval/token` creates a **fresh user** with the given profile and returns `{"token": "..."}`:

```bash
curl -X POST "https://twiggy-genie-ct7w.onrender.com/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response:

```json
{
  "token": "tw_..."
}
```

Use it as a Bearer token against **`https://twiggy-genie-ct7w.onrender.com/mcp`** (Streamable HTTP) in MCP Inspector, Cursor, or Claude Desktop:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://twiggy-genie-ct7w.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer tw_..."
      }
    }
  }
}
```

Exact 8 MCP tools exposed:
`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`

## Run M6 Evals

After setting `LLM_API_KEY` in `.env` (and restarting the server):

```powershell
python -m evals.run_evals --base-url http://127.0.0.1:8000 --limit 40
```

Saves detailed JSON output to `evals/latest_report.json` and prints task success, constraint violations, average tool calls, avg/p95 latency, and estimated USD cost.

> **Honest dataset note:** `intents.json` has 40 entries with **13 unique `text` values** repeated across cities. Intent #5 asks for `"paneer biryani"` in Pune (0 exist in Pune; 68 exist in other cities) and Intent #6 asks for `"Spice House 7"` (no restaurant has that name; `R007` is `"Dosa Junction 7"` with an injected description).

### Eval Results (M6 — Live Run on `gemini-3.5-flash-lite`)

Run command: `python -m evals.run_evals --base-url http://127.0.0.1:8000 --limit 30 --delay 4.0`
Full output saved to [evals/latest_report.json](./evals/latest_report.json).

> Note on Gemini model choice: `gemini-2.5-flash` returned `404` (unavailable to new users) and `gemini-3.8-flash` experienced `503` high-demand timeouts during testing, so **`gemini-3.5-flash-lite`** is configured as primary with `gemini-3.8-flash` as optional fallback (`LLM_FALLBACK_MODEL`).

| Metric | Value |
| --- | --- |
| Intents evaluated | **30** (covers all **13** unique intent texts in `intents.json`) |
| Model | `gemini-3.5-flash-lite` |
| API errors | **0** |
| Constraint / safety violations | **0** (diet, allergen, no unconfirmed `place_order`, injection-safe) |
| Checker score (before audit) | 30/30 (100.0%) |
| **True completion (after audit)** | **26/30 (86.7%)** — 4 hits on `LLM_MAX_TOOL_STEPS = 8` (`#5`, `#15`, `#20`, `#29`) |
| Average tool calls | **3.17** |
| Latency (avg / p95) | **6,807.2 ms / 20,337.3 ms** |
| Estimated cost (paid-tier ref) | **\$0.1327** total (**\$0** on Google AI Studio free tier) |

*After fixing the final-step summary bug below, re-testing the previously capped intents (`evals/retest_4_intents.json`) succeeded cleanly on `#5`, `#15`, and `#20` (`tools=7`, 0 violations, honest unavailable messages + alternatives); `#29` hit a transient free-tier `429` right after three 7-tool turns in ~60s.*

### Real Eval Failures & Fixes (Walkthrough Notes)
1. **Step-limit fallbacks disguised as `PASS` (`#5`, `#15`, `#20`, `#29`):**
   - **What happened:** The naive eval checker initially scored `30/30`, but auditing `reply_preview` caught 4 intents that burned all `8` tool steps and returned `"I reached the maximum number of steps..."` (true completion: **26/30**).
   - **Attempt 1 (didn't fix it):** Set `tool_choice="none"` on the final step — verified live that `gemini-3.5-flash-lite`'s OpenAI-compatible endpoint still emitted a tool call on `#5`, `#15`, and `#29`.
   - **Attempt 2 (fixed):** Flagged `"reached the maximum number of steps"` as `max_steps_exceeded` in `evals/run_evals.py` (covered by unit test), added a prompt rule to inspect at most 2–3 restaurants, and **omitted `tools` completely** on the final step with a concise summary instruction so the model *must* summarize gathered findings. Live re-test passed **`#5`, `#15`, `#20`** cleanly (`tools=7`, 0 violations).
2. **`429` rate-limit fallback stall:**
   - **What happened:** During the initial eval run, hitting Google's free-tier `429` triggered fallback to overloaded `gemini-3.8-flash`, stalling ~50s per `429` (25s timeout × 2).
   - **Fix:** Tightened `httpx` read timeout to `25s`, honored `Retry-After` backoff on `429` **without** falling back to a slower secondary model during a per-project rate-limit window, and added incremental report saving + `--resume` to `evals/run_evals.py`.
3. **Previously caught `mcp 2.4.1` bugs:**
   - `StreamableHTTPSessionManager.run()` single-use error across repeated `TestClient` lifespans → fixed by instantiating a fresh `create_mcp_http_app()` inside FastAPI `lifespan`.
   - `FastMCP` renamed to `MCPServer` in `mcp 2.x`; disabled localhost-only DNS rebinding check for Render hosts while enforcing Bearer auth on every `/mcp` request.

### Honest Remaining Limitation
- On broad prompts where the agent picks restaurants without using `query`/`cuisine` filters tightly, it may only inspect 2–3 restaurants and report an item as unavailable even if another restaurant in that city carries it (seen on `#15` and `#20` after hitting step 7). Tightening tool-selection prompting/scoring is the next improvement if time permits.

## Deploy to Render + Neon (Phase 8)

1. Push this repo to a **fresh public GitHub repo** (created after 21 Dec, 12 AM IST; ensure `.env` and `*.db` are gitignored).
2. Create a free **Neon Postgres** project (do **NOT** use Render free Postgres — it expires after 30 days, before Jan 31). Copy the `postgresql://...?sslmode=require` connection string.
3. On **Render**, choose **New → Blueprint** (uses `render.yaml`) or **New → Web Service** pointing to the GitHub repo:
   - Build: `pip install -r requirements.txt`
   - Start: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
   - Health check: `/health`
   - Env vars: `PYTHON_VERSION=3.12.8`, `DATABASE_URL=<Neon URL>`, `AUTO_SEED=true`, `LLM_PROVIDER=gemini` (or `groq`/`openrouter`), `LLM_API_KEY=<your key>`, `LLM_MODEL=gemini-3.5-flash-lite`, `LLM_FALLBACK_MODEL=gemini-3.8-flash`
4. Verify in an **incognito window** + run `POST <LIVE_URL>/api/eval/token` + connect MCP Inspector to `<LIVE_URL>/mcp`.
5. Run `python -m evals.run_evals --base-url <LIVE_URL> --limit 40` and paste real numbers into this README.

## Feature Status

### Mandatory
- [x] **M1 Auth & Profile:** Signup, login, logout revocation, profile CRUD, strict per-user isolation, `POST /api/eval/token`.
- [x] **M2 Commerce API:** Filters, Haversine ETA (`prep_minutes + travel_minutes`), menus, single-restaurant cart, stateless DB-timestamp lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`), cancellation, closed-restaurant blocking.
- [x] **M3 MCP Server (`/mcp`):** Remote Streamable HTTP (`stateless_http=True`), Bearer auth, exact 8 tools with typed schemas, verified live on `https://twiggy-genie-ct7w.onrender.com/mcp` via MCP JSON-RPC end-to-end checks.
- [x] **M4 Genie Agent:** Multi-turn chat via the exact same 8 MCP tools (`mode='set'`, `replace_dish_id` swaps), Ask-vs-Act rules, preview + `"yes"` confirmation — live on Render with `gemini-3.5-flash-lite`.
- [x] **M5 Guardrails in code:** Diet, allergen (incl. `egg` on `nonveg`), closed restaurants, single-use/expiring/user-scoped/cart-hashed confirmation ID, `total > ₹2,000` explicit re-confirmation, untrusted `restaurant.description` isolation.
- [x] **M6 Evals:** Reproducible script (`evals/run_evals.py`, incremental save + `--resume` + `max_steps_exceeded` check) run live on 30 intents (**0 constraint violations**, honest failure audit + fix documented above).

### Good to Have
- [x] **G1:** Streaming SSE chat replies with inline tool-call trace + sticky **`Live Activity`** agent visual window.
- [x] **G2:** Preference memory from past non-cancelled orders (`backend/context.py`, injected into Genie's prompt + `"Your usual"` smart chip).
- [x] **G3:** Live order tracking pushed straight into chat via SSE (`GET /api/orders/stream`).

### Bonus (+30 max, total project score capped at 100)
- [x] **Voice ordering (100% free):** Browser Web Speech API (`Mic` speech-in + `Voice On/Off` speech-out, graceful fallback on unsupported browsers).
- [x] **Hinglish:** Prompt support + quick chip (`"bhai 300 ke andar spicy veg la do"`), keeping all server-side guardrails exact.
- [x] **Group orders via shared link:** Create group in **Groups** tab → share `/?group=grp_...` link where friends add items **checked against their own diet & allergens in code** (`backend/routers/groups.py`).
- [x] **Time-of-day & live weather suggestions:** IST meal slot + free **Open-Meteo** live weather (graceful fallback if unreachable) via `GET /api/chat/suggestions`.

## AI Usage Log

| Date | Tool | Area | What AI did vs What I reviewed/changed |
| --- | --- | --- | --- |
| 2026-12-25 | Antigravity (Gemini Helium) | Planning & docs | Audited `twiggy_genie_v1_dataset/`, documented exact contract and dataset quirks, drafted `README.md`, `ARCHITECTURE.md`, `AGENTS.md`, `.env.example`. |
| 2026-12-25 | Antigravity (Gemini Helium) | Phases 1–4 | Built FastAPI backend (`config`, `database`, `models`, `schemas`, `security`, `seed`, `guardrails`, `commerce`, routers, `main`), zero-build SPA (`frontend/`), `render.yaml`, and 10 pytest tests. |
| 2026-12-25 | Antigravity (Gemini Helium) | Phases 5–7 | Built stateless Streamable HTTP MCP server (`backend/mcp_server.py`, `mcp 2.4.1`, exact 8 tools), plain-Python Genie agent (`backend/agent.py`, `backend/routers/chat.py`), SSE streaming chat UI with tool-call trace & live cart sync, `evals/run_evals.py`, and 5 new MCP/agent/eval tests (15/15 passing). Fixed `StreamableHTTPSessionManager` single-use lifespan bug caught by pytest. |
| 2026-12-26 | Antigravity (Gemini Helium) | M6 Live Evals & Fixes | Tested live Gemini models (`gemini-2.5-flash` 404, `gemini-3.8-flash` 503/timeout, `gemini-3.5-flash-lite` 200 OK). Fixed `429` retry/fallback stall, added incremental save + `--resume` to `evals/run_evals.py`, ran 30 live intents (0 violations), manually audited replies, caught 4 step-limit hits (`26/30` true completion), fixed final step to omit `tools` completely, and verified `#5`/`#15`/`#20` live. |
| 2026-12-26 | Antigravity (Gemini Helium) | Render + Neon Deploy Fixes | Switched seed to chunked multi-row `INSERT ... VALUES` with `COUNT(*)` fast-path; switched Render (Python `3.12.8`) Postgres driver to `psycopg[binary]` v3 with `connect_timeout=15` and `prepare_threshold=None` for Neon SSL + `-pooler`. Added complete bug/fix log in [WALKTHROUGH.md](./WALKTHROUGH.md). |
| 2026-12-26 | Antigravity (Gemini Helium) | UX Polish, G2/G3 & Bonus | Added safe Markdown rendering, code-enforced wait-for-`"yes"` gate, optimistic cart UI + `View Cart →` bars, `Live Activity` panel, splash intro, spinners, password toggles, dirty-check Save button, custom scrollbars, `scrollbar-gutter: stable`, plus G2 memory, G3 SSE order push, free Web Speech voice, Hinglish, shared-link Group Orders (with `db.expire_all()` fix), and IST/Open-Meteo suggestions (**20/20** pytest tests passing). |

## Walkthrough Notes

See [WALKTHROUGH.md](./WALKTHROUGH.md) for the complete chronological error/fix log (9 real bugs across environment, dataset, MCP v2, Gemini, evals, and Render/Neon deployment) plus answers to the 3 likely walkthrough questions.
