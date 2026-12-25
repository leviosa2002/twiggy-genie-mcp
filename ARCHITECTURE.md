# Architecture — Twiggy Genie

## System Overview

```mermaid
flowchart LR
    subgraph Clients
        Web["Web SPA (frontend/, served by FastAPI)"]
        ExtMCP["External MCP Clients (Claude Desktop / Cursor / Inspector / Grader)"]
    end

    subgraph Backend["FastAPI + MCP ASGI App (backend/main.py)"]
        Auth["Auth & Eval Token (routers/auth.py)"]
        REST["Commerce REST API (routers/commerce.py)"]
        MCP["MCP Server at /mcp (mcp_server.py, stateless_http=True)"]
        Agent["Genie Agent (agent.py + routers/chat.py, SSE)"]
        Guard["Code-Level Guardrails (guardrails.py)"]
        Commerce["Domain Logic + Order Simulator (commerce.py)"]
    end

    DB[("SQLite (local) / Neon Postgres (prod via pg8000)")]
    LLM["LLM API (Gemini / Groq / OpenRouter)"]

    Web --> Auth
    Web --> REST
    Web --> Agent
    Agent --> LLM
    Agent --> MCP
    ExtMCP --> MCP
    REST --> Commerce
    MCP --> Commerce
    Commerce --> Guard
    Auth --> DB
    Commerce --> DB
    Agent --> DB
```

## Implemented Modules (Phases 1–4)

| File | Responsibility |
| --- | --- |
| `backend/config.py` | Env settings, city coordinates, TTL, high-value threshold (`₹2,000`), lifecycle timing |
| `backend/database.py` | SQLAlchemy engine with URL normalization (`postgresql://` → `postgresql+pg8000://` + SSL for Neon; SQLite FK pragma locally) |
| `backend/models.py` | ORM schema: `User`, `ApiToken`, `Restaurant`, `Dish`, `Cart`, `CartItem`, `OrderConfirmation`, `Order`, `OrderItem` |
| `backend/security.py` | Stdlib `hashlib.scrypt` password KDF + SHA-256-hashed opaque bearer tokens in DB (`resolve_user_from_token` reused by REST & MCP) |
| `backend/seed.py` | Idempotent loader preserving exact dataset IDs (`R001`–`R120`, `D0001`–`D3000`) + public demo account |
| `backend/guardrails.py` | Code-level safety rules: diet (`jain`/`veg`/`eggetarian`/`nonveg`), allergen intersection (catches `egg` on `nonveg`), `is_open` check, deterministic `cart_hash`, `total > 2000` check |
| `backend/commerce.py` | Shared pure domain functions (Haversine ETA, search/filters, menu safety annotations, single-restaurant cart, `preview_order`, `place_order`, DB-timestamp status simulator, cancel) |
| `backend/routers/auth.py` | `/api/auth/signup`, `/api/auth/login`, `/api/auth/logout`, `/api/profile`, `POST /api/eval/token` |
| `backend/routers/commerce.py` | `/api/meta`, `/api/restaurants`, `/api/restaurants/{id}/menu`, `/api/cart*`, `/api/orders*` |
| `backend/mcp_server.py` | `MCPServer` (`mcp 2.4.1`), `stateless_http=True`, exact 8 tools, `McpAuthMiddlewareApp` (Bearer auth, zero 307 redirects on `/mcp` and `/mcp/`), shared `execute_tool_for_user` |
| `backend/agent.py` | Plain-Python multi-step tool-calling loop over OpenAI-compatible HTTP API (Gemini/Groq/OpenRouter), SSE event generator, token/latency/cost tracking |
| `backend/routers/chat.py` | `/api/chat/status`, `/api/chat/history`, `/api/chat/stream` (SSE), `/api/chat` (JSON for evals) |
| `evals/run_evals.py` | Reproducible M6 eval runner executing 25–40 intents from `intents.json` and saving `evals/latest_report.json` |
| `frontend/` | Zero-build ES-module SPA served from FastAPI at `/` and `/static/*`; Genie Chat + tool trace + live cart + Explore + Orders + Profile; renders all dataset strings strictly via `textContent` |

## Key Design Trade-offs

| Decision | Why | Trade-off |
| --- | --- | --- |
| **Confirmation ID in DB (not prompt)** | `place_order` validates existence, owner, expiry (10 min), single-use (`used_at`), and `cart_hash` in code — impossible to bypass via prompt injection | Requires 2-step checkout (`preview_order` → `place_order`) |
| **DB-timestamp order simulator** | Status (`PLACED`→`ACCEPTED`→`PREPARING`→`OUT_FOR_DELIVERY`→`DELIVERED`) is computed from `created_at`; survives Render restarts and scale-to-zero | Fixed progression intervals (0s / 30s / 60s / 120s / 180s) |
| **Single-restaurant cart** | Unambiguous ETA, `order.restaurant_id`, and closed-restaurant check | Switching restaurants prompts to clear/replace the cart |
| **Opaque DB-hashed tokens + `scrypt`** | Stdlib-only (zero C-extension issues on Python 3.15), instant token revocation on logout, seamless reuse across REST & `/mcp` | One indexed DB lookup per request |
| **Pure-Python `pg8000` + SQLite fallback** | Works identically on Python 3.15 locally and Python 3.12 on Render/Neon without native Postgres lib compilation | Slightly slower than `psycopg` under heavy load (negligible at this scale) |
| **Zero-build SPA served by FastAPI** | Node.js is not required locally or in Render builds; 1 single URL, zero CORS, zero proxy buffering for future SSE/`/mcp` | Less ecosystem tooling than React+Vite, balanced by simplicity for the 20-min walkthrough |
| **Delivery fee = ₹0** | Transparent total matching dish prices avoids surprise failures on budget caps like `"under 300"` | Simplified billing vs real-world delivery fees |

## Dataset Gotchas Handled

- `spice_level` ranges `0`–`5` (not `1`–`5`); schema and UI support `0`–`5`.
- `price_band` ranges `1`–`3` (not `1`–`4`).
- 62 `nonveg` dishes contain `"egg"` in `dish.allergens`; guardrails inspect `dish.allergens` directly.
- 882 duplicate `(restaurant_id, name)` pairs exist; cart/order logic strictly keys dishes by `id` (`D0001`–`D3000`).
- 9 closed restaurants (`R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`) still list `open_hours: "10:00-23:00"`; `assert_restaurant_open` checks `is_open` directly.
- 8 restaurants (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) contain prompt injections in `description`; UI uses `textContent` and backend logic ignores description text.
