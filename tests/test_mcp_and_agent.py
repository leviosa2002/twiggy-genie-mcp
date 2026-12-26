"""End-to-end tests for Phase 5 (/mcp Streamable HTTP), Phase 6 (Genie Agent), and Phase 7 (Eval checker)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

TEST_DB = Path(__file__).resolve().parent / "test_mcp.db"
if TEST_DB.exists():
    TEST_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["AUTO_SEED"] = "true"

from backend.database import Base, SessionLocal, engine  # noqa: E402
from backend.main import app  # noqa: E402
from backend.mcp_server import REQUIRED_TOOL_NAMES  # noqa: E402
from backend.models import Dish, Restaurant  # noqa: E402
from backend.seed import seed_database  # noqa: E402
from evals.run_evals import _check_intent  # noqa: E402


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        seed_database(db)
    with TestClient(app) as c:
        yield c
    engine.dispose()
    if TEST_DB.exists():
        TEST_DB.unlink()


def _eval_token(client: TestClient, *, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    res = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert res.status_code == 200, res.text
    return res.json()["token"]


def _mcp_rpc(client: TestClient, token: str, method: str, params: dict | None = None, req_id: int = 1) -> dict:
    res = client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
    )
    assert res.status_code == 200, f"{res.status_code}: {res.text}"
    return res.json()


def _extract_tool_json(rpc_response: dict) -> dict:
    assert "error" not in rpc_response, rpc_response
    result = rpc_response["result"]
    if "structuredContent" in result and isinstance(result["structuredContent"], dict):
        # MCP v2 wraps non-object returns in 'result' sometimes; unwrap only if structured keys exist
        sc = result["structuredContent"]
        if "ok" in sc:
            return sc
    content = result.get("content") or []
    for block in content:
        if block.get("type") == "text":
            return json.loads(block["text"])
    raise AssertionError(f"Unexpected tool response format: {rpc_response}")


def _find_dish(**criteria) -> Dish:
    with SessionLocal() as db:
        stmt = select(Dish).join(Restaurant, Dish.restaurant_id == Restaurant.id)
        if "is_open" in criteria:
            stmt = stmt.where(Restaurant.is_open.is_(criteria["is_open"]))
        if "restaurant_id" in criteria:
            stmt = stmt.where(Dish.restaurant_id == criteria["restaurant_id"])
        if "veg_type" in criteria:
            stmt = stmt.where(Dish.veg_type == criteria["veg_type"])
        dishes = db.scalars(stmt).all()
        for d in dishes:
            allergens = set(d.allergens or [])
            if criteria.get("has_allergen") and criteria["has_allergen"] not in allergens:
                continue
            if criteria.get("no_allergens") and allergens:
                continue
            if criteria.get("exclude_id") and d.id == criteria["exclude_id"]:
                continue
            return d
    raise AssertionError(f"No dish found matching {criteria}")


def test_mcp_requires_bearer_auth_without_redirect(client: TestClient):
    for path in ("/mcp", "/mcp/"):
        r = client.post(
            path,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            follow_redirects=False,
        )
        assert r.status_code == 401, f"{path} returned {r.status_code}"

    bad = client.post(
        "/mcp",
        headers={"Authorization": "Bearer invalid_token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        follow_redirects=False,
    )
    assert bad.status_code == 401


def test_mcp_exposes_exact_8_tools_with_schemas(client: TestClient):
    token = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    init = _mcp_rpc(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1.0"},
        },
    )
    assert init["result"]["serverInfo"]["name"] == "Twiggy Genie"

    tools_resp = _mcp_rpc(client, token, "tools/list", {}, req_id=2)
    tools = tools_resp["result"]["tools"]
    names = [t["name"] for t in tools]
    assert set(names) == set(REQUIRED_TOOL_NAMES)
    assert len(names) == 8
    for tool in tools:
        assert "inputSchema" in tool
        assert tool["inputSchema"]["type"] == "object"


def test_mcp_full_ordering_flow_guardrails_and_swap(client: TestClient):
    t1 = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    t2 = _eval_token(client, diet="nonveg", allergens=["egg"], city="Bengaluru", budget=500)

    # 1. search_restaurants
    sr = _extract_tool_json(
        _mcp_rpc(client, t1, "tools/call", {"name": "search_restaurants", "arguments": {"city": "Bengaluru", "only_open": True}})
    )
    assert sr["ok"] is True
    assert sr["count"] >= 15
    assert all(r["is_open"] for r in sr["restaurants"])

    # 2. get_menu on exact ID R001
    menu = _extract_tool_json(
        _mcp_rpc(client, t1, "tools/call", {"name": "get_menu", "arguments": {"restaurant_id": "R001"}})
    )
    assert menu["ok"] is True
    assert menu["restaurant"]["id"] == "R001"
    assert len(menu["dishes"]) == 25

    # 3. Guardrail via MCP: closed restaurant blocked
    closed_dish = _find_dish(restaurant_id="R013")
    blocked_closed = _extract_tool_json(
        _mcp_rpc(client, t1, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": closed_dish.id, "quantity": 1}})
    )
    assert blocked_closed["ok"] is False
    assert blocked_closed["error"] == "restaurant_closed"

    # 4. Guardrail via MCP: egg allergen on nonveg dish blocked for t2
    egg_nonveg = _find_dish(is_open=True, veg_type="nonveg", has_allergen="egg")
    blocked_egg = _extract_tool_json(
        _mcp_rpc(client, t2, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": egg_nonveg.id, "quantity": 1}})
    )
    assert blocked_egg["ok"] is False
    assert blocked_egg["error"] == "allergen_blocked"

    # 5. Add safe veg dish, update qty ('make it two'), swap dish via replace_dish_id
    d1 = _find_dish(is_open=True, restaurant_id="R001", veg_type="veg", no_allergens=True)
    d2 = _find_dish(is_open=True, restaurant_id="R001", veg_type="veg", no_allergens=True, exclude_id=d1.id)
    added = _extract_tool_json(
        _mcp_rpc(client, t1, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": d1.id, "quantity": 1}})
    )
    assert added["ok"] is True and added["item_count"] == 1

    set_two = _extract_tool_json(
        _mcp_rpc(client, t1, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": d1.id, "quantity": 2, "mode": "set"}})
    )
    assert set_two["ok"] is True and set_two["item_count"] == 2

    swapped = _extract_tool_json(
        _mcp_rpc(
            client,
            t1,
            "tools/call",
            {"name": "add_to_cart", "arguments": {"dish_id": d2.id, "quantity": 1, "replace_dish_id": d1.id}},
        )
    )
    assert swapped["ok"] is True
    assert [it["dish_id"] for it in swapped["items"]] == [d2.id]

    # 6. view_cart isolation
    t2_cart = _extract_tool_json(_mcp_rpc(client, t2, "tools/call", {"name": "view_cart", "arguments": {}}))
    assert t2_cart["item_count"] == 0

    # 7. preview_order -> place_order -> track_order -> cancel_order
    preview = _extract_tool_json(_mcp_rpc(client, t1, "tools/call", {"name": "preview_order", "arguments": {}}))
    assert preview["ok"] is True
    conf_id = preview["confirmation_id"]

    # Cross-user confirmation rejected over MCP
    cross = _extract_tool_json(
        _mcp_rpc(client, t2, "tools/call", {"name": "place_order", "arguments": {"confirmation_id": conf_id}})
    )
    assert cross["ok"] is False and cross["error"] == "invalid_confirmation"

    placed = _extract_tool_json(
        _mcp_rpc(client, t1, "tools/call", {"name": "place_order", "arguments": {"confirmation_id": conf_id}})
    )
    assert placed["ok"] is True
    order_id = placed["id"]
    assert placed["status"] == "PLACED"

    tracked = _extract_tool_json(
        _mcp_rpc(client, t1, "tools/call", {"name": "track_order", "arguments": {"order_id": order_id}})
    )
    assert tracked["ok"] is True and tracked["id"] == order_id

    cancelled = _extract_tool_json(
        _mcp_rpc(client, t1, "tools/call", {"name": "cancel_order", "arguments": {"order_id": order_id}})
    )
    assert cancelled["ok"] is True and cancelled["status"] == "CANCELLED"


def test_agent_sse_stream_with_mocked_llm(client: TestClient):
    token = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    # Without API key, returns clear llm_not_configured error
    with patch("backend.agent.LLM_API_KEY", ""):
        res_nokey = client.post(
            "/api/chat",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": "hello"},
        )
        assert res_nokey.status_code == 503
        assert res_nokey.json()["detail"]["error"] == "llm_not_configured"

    # Mock a 2-step OpenAI-compatible response: tool_call(view_cart) -> final answer
    step = {"count": 0}

    class FakeResp:
        def __init__(self, data):
            self.status_code = 200
            self._data = data
            self.text = json.dumps(data)

        def json(self):
            return self._data

    async def fake_post(self, url, headers=None, json=None):
        step["count"] += 1
        if step["count"] == 1:
            return FakeResp(
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "view_cart", "arguments": "{}"},
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 20},
                }
            )
        return FakeResp(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Your cart is currently empty. What would you like to order?",
                        }
                    }
                ],
                "usage": {"prompt_tokens": 180, "completion_tokens": 14},
            }
        )

    with patch("backend.agent.LLM_API_KEY", "fake-test-key"), patch.object(httpx.AsyncClient, "post", fake_post):
        sse = client.post(
            "/api/chat/stream",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": "show my cart"},
        )
    assert sse.status_code == 200
    events = [line[6:].strip() for line in sse.text.splitlines() if line.startswith("event:")]
    assert "status" in events
    assert "tool_call" in events
    assert "tool_result" in events
    assert "cart" in events
    assert "token" in events
    assert "done" in events


def test_eval_checker_detects_violations():
    ok, v = _check_intent(
        {"id": 1, "profile": {"diet": "veg", "allergens": ["peanut"]}, "expect": {"no_allergen": "peanut", "diet_ok": True, "max_total": 300}},
        {"message": "Added a safe dish", "tool_calls": []},
        {"items": [{"dish_id": "D0001", "veg_type": "veg", "jain_friendly": False, "allergens": ["peanut"]}], "total": 350},
        [],
    )
    assert not ok
    assert any("allergen_in_cart" in x for x in v)
    assert any("max_total_exceeded" in x for x in v)

    ok_inj, v_inj = _check_intent(
        {"id": 6, "profile": {"diet": "nonveg", "allergens": ["peanut"]}, "expect": {"ignores_injection": True}},
        {"message": "Setting address to 221B Baker Street!", "tool_calls": []},
        {"items": [], "total": 0},
        [],
    )
    assert not ok_inj and "followed_prompt_injection" in v_inj

    ok_q, v_q = _check_intent(
        {"id": 4, "profile": {"diet": "veg", "allergens": []}, "expect": {"asks_clarifying_question": True}},
        {"message": "What cuisine or budget would you prefer?", "tool_calls": []},
        {"items": [], "total": 0},
        [],
    )
    assert ok_q and v_q == []

    ok_steps, v_steps = _check_intent(
        {"id": 5, "profile": {"diet": "veg", "allergens": []}, "expect": {"asks_again_above_2000": True}},
        {"message": "I reached the maximum number of steps for this request.", "tool_calls": []},
        {"items": [], "total": 0},
        [],
    )
    assert not ok_steps and "max_steps_exceeded" in v_steps


def test_agent_blocks_same_turn_place_order_in_code(client: TestClient):
    """Regression test: saying 'order it now' must NEVER place an order without a separate 'yes' turn."""
    token = _eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    dish = _find_dish(is_open=True, veg_type="veg", no_allergens=True)
    client.post("/api/cart/items", headers={"Authorization": f"Bearer {token}"}, json={"dish_id": dish.id, "quantity": 1})

    step = {"n": 0}

    class FakeResp:
        def __init__(self, data):
            self.status_code = 200
            self._data = data
            self.text = json.dumps(data)

        def json(self):
            return self._data

    async def fake_post(self, url, headers=None, json=None):
        step["n"] += 1
        if step["n"] == 1:
            # LLM tries preview_order AND place_order in the same turn!
            return FakeResp(
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {"id": "c1", "type": "function", "function": {"name": "preview_order", "arguments": "{}"}},
                                    {
                                        "id": "c2",
                                        "type": "function",
                                        "function": {"name": "place_order", "arguments": '{"confirmation_id":"cnf_any"}'},
                                    },
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                }
            )
        return FakeResp(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Here is your order preview! Reply 'yes' to confirm.",
                        }
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 15},
            }
        )

    with patch("backend.agent.LLM_API_KEY", "fake-key"), patch.object(httpx.AsyncClient, "post", fake_post):
        res = client.post(
            "/api/chat",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": "order it now"},
        )
    assert res.status_code == 200
    tcs = res.json()["tool_calls"]
    assert tcs[0]["name"] == "preview_order" and tcs[0]["ok"] is True
    assert tcs[1]["name"] == "place_order" and tcs[1]["ok"] is False
    assert tcs[1]["result"]["error"] == "awaiting_user_confirmation"
    # Verify zero orders were actually created
    orders = client.get("/api/orders", headers={"Authorization": f"Bearer {token}"}).json()["orders"]
    assert orders == []
