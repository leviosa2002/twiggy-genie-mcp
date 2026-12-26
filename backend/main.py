"""Twiggy Genie FastAPI application entry point (+ Streamable HTTP MCP at /mcp)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from backend.config import AUTO_SEED, FRONTEND_DIR
from backend.database import DB_TARGET_LABEL, SessionLocal
from backend.guardrails import GuardrailError
from backend.mcp_server import McpAuthMiddlewareApp, create_mcp_http_app
from backend.routers import auth, chat, commerce, groups
from backend.seed import init_and_seed

app: McpAuthMiddlewareApp


@asynccontextmanager
async def lifespan(_app: FastAPI):
    print(f"DB target: {DB_TARGET_LABEL}", flush=True)
    if AUTO_SEED:
        print("Checking/seeding database...", flush=True)
        try:
            seed_result = init_and_seed()
            print(f"Database ready: {seed_result}", flush=True)
        except Exception as exc:
            print(f"DATABASE INIT ERROR: {type(exc).__name__}: {exc}", flush=True)
            raise
    # Create a fresh MCP Streamable HTTP app per lifespan so session_manager.run() is always fresh.
    mcp_http_app = create_mcp_http_app()
    app.set_mcp_app(mcp_http_app)
    async with mcp_http_app.router.lifespan_context(mcp_http_app):
        yield


api_app = FastAPI(
    title="Twiggy Genie",
    version="1.0.0",
    description="Twiggy Commerce API, Remote MCP Server (/mcp), Guardrails, and Genie Chat Agent.",
    lifespan=lifespan,
)


@api_app.exception_handler(GuardrailError)
async def _guardrail_exception_handler(_request: Request, exc: GuardrailError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.code, "message": exc.message, "details": exc.details},
    )


@api_app.get("/health")
def health() -> dict:
    """Lightweight health check for Render and uptime monitors."""
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ok"}


api_app.include_router(auth.router)
api_app.include_router(commerce.router)
api_app.include_router(chat.router)
api_app.include_router(groups.router)

if FRONTEND_DIR.exists():
    api_app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@api_app.get("/", include_in_schema=False)
def serve_index():
    index_file = FRONTEND_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"message": "Twiggy Genie API is running. Visit /docs for OpenAPI schema."}


# Wrap FastAPI app so /mcp and /mcp/ enforce Bearer auth and route directly with zero 307 redirects.
app = McpAuthMiddlewareApp(api_app)
