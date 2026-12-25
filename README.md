# Twiggy Genie

Order food from any AI assistant over MCP — built for India AI Open, Round 2 (AI Engineer · Build).

> **Current status:** Code complete for **Phases 1–7** (Auth + Profile + `POST /api/eval/token`, Commerce API + Order Simulator, Code-Level Guardrails, Stateless Streamable HTTP MCP server at `/mcp` with exact 8 tools, Genie streaming chat UI with visible tool-call trace + live cart sync, and reproducible M6 eval script). **15/15 automated tests pass locally.** Remaining manual steps: add your `LLM_API_KEY` to run live M6 eval numbers, verify in MCP Inspector, and deploy to Render + Neon.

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
curl -X POST "<BASE_URL>/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response:

```json
{
  "token": "tw_..."
}
```

Use it as a Bearer token against **`<BASE_URL>/mcp`** (Streamable HTTP) in MCP Inspector, Cursor, or Claude Desktop:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "<BASE_URL>/mcp",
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

### Eval Results (M6)

`Pending live run — add LLM_API_KEY to .env and run python -m evals.run_evals to fill in honest metrics (no numbers fabricated).`

| Metric | Value |
| --- | --- |
| Intents evaluated | `Pending LLM_API_KEY` |
| Task success | `Pending LLM_API_KEY` |
| Constraint violations | `Pending LLM_API_KEY` |
| Average tool calls | `Pending LLM_API_KEY` |
| Latency (avg / p95) | `Pending LLM_API_KEY` |
| Estimated cost | `Pending LLM_API_KEY` |

### Real Bugs Caught & Fixed During Build
- **`mcp 2.4.1` `StreamableHTTPSessionManager.run()` single-use error:** Re-entering FastAPI's `lifespan` across repeated `TestClient` sessions raised `RuntimeError`. Fixed by instantiating a fresh `create_mcp_http_app()` inside `lifespan` and attaching it to `McpAuthMiddlewareApp`.
- **`mcp 2.x` rename & DNS rebinding protection:** `FastMCP` was renamed to `MCPServer` in `mcp 2.x`, and default DNS rebinding protection would reject non-localhost `Host` headers on Render (`421`). Configured `TransportSecuritySettings(enable_dns_rebinding_protection=False)` while enforcing Bearer auth on every `/mcp` request.

## Deploy to Render + Neon (Phase 8)

1. Push this repo to a **fresh public GitHub repo** (created after 21 Dec, 12 AM IST; ensure `.env` and `*.db` are gitignored).
2. Create a free **Neon Postgres** project (do **NOT** use Render free Postgres — it expires after 30 days, before Jan 31). Copy the `postgresql://...?sslmode=require` connection string.
3. On **Render**, choose **New → Blueprint** (uses `render.yaml`) or **New → Web Service** pointing to the GitHub repo:
   - Build: `pip install -r requirements.txt`
   - Start: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
   - Health check: `/health`
   - Env vars: `PYTHON_VERSION=3.12.8`, `DATABASE_URL=<Neon URL>`, `AUTO_SEED=true`, `LLM_PROVIDER=gemini` (or `groq`/`openrouter`), `LLM_API_KEY=<your key>`, `LLM_MODEL=gemini-2.5-flash`
4. Verify in an **incognito window** + run `POST <LIVE_URL>/api/eval/token` + connect MCP Inspector to `<LIVE_URL>/mcp`.
5. Run `python -m evals.run_evals --base-url <LIVE_URL> --limit 40` and paste real numbers into this README.

## Feature Status

### Mandatory
- [x] **M1 Auth & Profile:** Signup, login, logout revocation, profile CRUD, strict per-user isolation, `POST /api/eval/token`.
- [x] **M2 Commerce API:** Filters, Haversine ETA (`prep_minutes + travel_minutes`), menus, single-restaurant cart, stateless DB-timestamp lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`), cancellation, closed-restaurant blocking.
- [x] **M3 MCP Server (`/mcp`):** Remote Streamable HTTP (`stateless_http=True`), Bearer auth, exact 8 tools with typed schemas, verified via automated MCP JSON-RPC tests *(run MCP Inspector on live URL after deploy)*.
- [x] **M4 Genie Agent:** Multi-turn chat via the exact same 8 MCP tools (`mode='set'`, `replace_dish_id` swaps), Ask-vs-Act rules, preview + `"yes"` confirmation *(requires `LLM_API_KEY` for live turns)*.
- [x] **M5 Guardrails in code:** Diet, allergen (incl. `egg` on `nonveg`), closed restaurants, single-use/expiring/user-scoped/cart-hashed confirmation ID, `total > ₹2,000` explicit re-confirmation, untrusted `restaurant.description` isolation.
- [~] **M6 Evals:** Reproducible script (`evals/run_evals.py`) + checker unit tests ready; live numbers pending `LLM_API_KEY`.

### Good to Have
- [x] **G1:** Streaming SSE chat replies with collapsible tool-call trace & live cart sync.
- [ ] **G2:** Preference memory from past orders.
- [ ] **G3:** Live order tracking pushed into chat (SSE/WS).

## AI Usage Log

| Date | Tool | Area | What AI did vs What I reviewed/changed |
| --- | --- | --- | --- |
| 2026-12-25 | Antigravity (Gemini Helium) | Planning & docs | Audited `twiggy_genie_v1_dataset/`, documented exact contract and dataset quirks, drafted `README.md`, `ARCHITECTURE.md`, `AGENTS.md`, `.env.example`. |
| 2026-12-25 | Antigravity (Gemini Helium) | Phases 1–4 | Built FastAPI backend (`config`, `database`, `models`, `schemas`, `security`, `seed`, `guardrails`, `commerce`, routers, `main`), zero-build SPA (`frontend/`), `render.yaml`, and 10 pytest tests. |
| 2026-12-25 | Antigravity (Gemini Helium) | Phases 5–7 | Built stateless Streamable HTTP MCP server (`backend/mcp_server.py`, `mcp 2.4.1`, exact 8 tools), plain-Python Genie agent (`backend/agent.py`, `backend/routers/chat.py`), SSE streaming chat UI with tool-call trace & live cart sync, `evals/run_evals.py`, and 5 new MCP/agent/eval tests (15/15 passing). Fixed `StreamableHTTPSessionManager` single-use lifespan bug caught by pytest. |
