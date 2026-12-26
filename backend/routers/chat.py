"""Genie Agent chat endpoints (SSE streaming + JSON endpoint for evals)."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agent import resolve_llm_config, run_agent_turn
from backend.context import build_smart_suggestions
from backend.database import get_db
from backend.models import ChatMessage, User
from backend.security import get_current_user

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=40)


def _format_sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/status")
def chat_status() -> dict:
    _url, model, api_key = resolve_llm_config()
    return {"configured": bool(api_key), "model": model}


@router.get("/suggestions")
def smart_suggestions(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """G2 + Bonus: personalized suggestions from order history, IST time-of-day, and live weather."""
    return build_smart_suggestions(db, user)


@router.get("/history")
def chat_history(
    conversation_id: str = Query(..., min_length=1, max_length=40),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    stmt = (
        select(ChatMessage)
        .where(ChatMessage.user_id == user.id, ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at.asc())
    )
    rows = db.scalars(stmt).all()
    return {
        "conversation_id": conversation_id,
        "messages": [
            {
                "id": r.id,
                "role": r.role,
                "content": r.content,
                "tool_calls": r.tool_calls or [],
                "created_at": r.created_at.isoformat() + "Z",
            }
            for r in rows
        ],
    }


@router.post("/stream")
async def chat_stream(
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv_id = payload.conversation_id or f"chat_{uuid.uuid4().hex[:10]}"

    async def event_gen():
        async for event_name, data in run_agent_turn(db, user, payload.message.strip(), conv_id):
            yield _format_sse(event_name, data)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("")
async def chat_once(
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Non-streaming chat endpoint (used by evals/run_evals.py)."""
    conv_id = payload.conversation_id or f"chat_{uuid.uuid4().hex[:10]}"
    done_payload: dict | None = None
    error_payload: dict | None = None
    async for event_name, data in run_agent_turn(db, user, payload.message.strip(), conv_id):
        if event_name == "done":
            done_payload = data
        elif event_name == "error":
            error_payload = data
    if error_payload:
        status_code = 503 if error_payload.get("error") == "llm_not_configured" else 502
        raise HTTPException(status_code=status_code, detail=error_payload)
    return done_payload or {"conversation_id": conv_id, "message": "", "tool_calls": []}
