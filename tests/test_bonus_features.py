"""Tests for G2 (preference memory), G3 (SSE stream auth), and Bonus (suggestions, Hinglish, group orders)."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

TEST_DB = Path(__file__).resolve().parent / "test_bonus.db"
if TEST_DB.exists():
    TEST_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["AUTO_SEED"] = "true"

from backend.agent import build_system_prompt  # noqa: E402
from backend.context import build_preference_memory  # noqa: E402
from backend.database import Base, SessionLocal, engine  # noqa: E402
from backend.main import app  # noqa: E402
from backend.models import Dish, Restaurant, User  # noqa: E402
from backend.seed import seed_database  # noqa: E402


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


def _token(client: TestClient, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    r = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert r.status_code == 200
    return r.json()["token"]


def _dish(restaurant_id: str, **kw) -> Dish:
    with SessionLocal() as db:
        dishes = db.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id)).all()
        for d in dishes:
            if kw.get("veg_type") and d.veg_type != kw["veg_type"]:
                continue
            if kw.get("no_allergens") and d.allergens:
                continue
            if kw.get("has_allergen") and kw["has_allergen"] not in (d.allergens or []):
                continue
            return d
    raise AssertionError(f"No dish in {restaurant_id} matching {kw}")


def test_g2_preference_memory_and_suggestions(client: TestClient):
    tok = _token(client, diet="veg", allergens=[], city="Bengaluru", budget=600)
    h = {"Authorization": f"Bearer {tok}"}

    safe_dish = _dish("R001", veg_type="veg", no_allergens=True)
    # Place one completed order
    client.post("/api/cart/items", headers=h, json={"dish_id": safe_dish.id, "quantity": 2})
    pv = client.post("/api/orders/preview", headers=h).json()
    placed = client.post("/api/orders", headers=h, json={"confirmation_id": pv["confirmation_id"]}).json()
    assert placed["status"] == "PLACED"

    # Place a second order and cancel it (must NOT pollute preference memory)
    client.post("/api/cart/items", headers=h, json={"dish_id": safe_dish.id, "quantity": 1})
    pv2 = client.post("/api/orders/preview", headers=h).json()
    ord2 = client.post("/api/orders", headers=h, json={"confirmation_id": pv2["confirmation_id"]}).json()
    client.post(f"/api/orders/{ord2['id']}/cancel", headers=h)

    with patch("backend.context.fetch_city_weather", return_value={"temp_c": 24, "condition": "Light rain", "is_rainy": True, "is_hot": False, "is_cool": False}):
        sug = client.get("/api/chat/suggestions", headers=h)
    assert sug.status_code == 200
    body = sug.json()
    assert body["memory"]["order_count"] == 1
    assert body["memory"]["top_dishes"][0]["dish_id"] == safe_dish.id
    assert any("Your usual" in s["label"] for s in body["suggestions"])
    assert any("Rainy" in s["label"] for s in body["suggestions"])
    assert any("Hinglish" in s["label"] for s in body["suggestions"])


def test_hinglish_and_context_in_system_prompt(client: TestClient):
    with SessionLocal() as db:
        user = db.scalars(select(User)).first()
        mem = build_preference_memory(db, user)
        prompt = build_system_prompt(
            user,
            {"items": []},
            memory=mem,
            time_of_day={"slot": "dinner", "label": "Night · Dinner", "time_ist": "09:30 PM IST"},
            weather={"temp_c": 22, "condition": "Clear sky"},
        )
    assert "Hinglish" in prompt
    assert "Night · Dinner" in prompt
    assert "22°C" in prompt


def test_g3_order_stream_rejects_bad_token(client: TestClient):
    res = client.get("/api/orders/stream?token=invalid_token")
    assert res.status_code == 401


def test_bonus_group_orders_shared_link_and_member_guardrails(client: TestClient):
    host_tok = _token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    h = {"Authorization": f"Bearer {host_tok}"}

    # Closed restaurant R013 blocked
    bad_grp = client.post("/api/groups", headers=h, json={"restaurant_id": "R013", "title": "Closed Test"})
    assert bad_grp.status_code == 400
    assert bad_grp.json()["error"] == "restaurant_closed"

    # Host creates group on open restaurant R001
    grp = client.post("/api/groups", headers=h, json={"restaurant_id": "R001", "title": "Team Lunch"})
    assert grp.status_code == 201
    gid = grp.json()["id"]
    assert grp.json()["share_path"] == f"/?group={gid}"

    # Friend (NO auth token!) views shared group + menu
    public = client.get(f"/api/groups/{gid}")
    assert public.status_code == 200
    assert len(public.json()["menu"]) == 25

    # Vegetarian friend blocked from nonveg dish
    nonveg_dish = _dish("R001", veg_type="nonveg")
    blk_diet = client.post(
        f"/api/groups/{gid}/items",
        json={"member_name": "Asha", "member_diet": "veg", "member_allergens": [], "dish_id": nonveg_dish.id, "quantity": 1},
    )
    assert blk_diet.status_code == 400
    assert blk_diet.json()["error"] == "diet_blocked"

    # Safe veg dish succeeds for Asha; friend Rohan adds nonveg dish
    veg_dish = _dish("R001", veg_type="veg", no_allergens=True)
    added1 = client.post(
        f"/api/groups/{gid}/items",
        json={"member_name": "Asha", "member_diet": "veg", "member_allergens": [], "dish_id": veg_dish.id, "quantity": 1},
    )
    assert added1.status_code == 200
    added2 = client.post(
        f"/api/groups/{gid}/items",
        json={"member_name": "Rohan", "member_diet": "nonveg", "member_allergens": [], "dish_id": nonveg_dish.id, "quantity": 1},
    )
    assert added2.status_code == 200
    data = added2.json()
    assert data["item_count"] == 2
    assert {m["member_name"] for m in data["members"]} == {"Asha", "Rohan"}
    assert data["total"] == veg_dish.price + nonveg_dish.price

    # Remove item works cleanly
    item_id = data["items"][0]["id"]
    removed = client.delete(f"/api/groups/{gid}/items/{item_id}")
    assert removed.status_code == 200
    assert removed.json()["item_count"] == 1
