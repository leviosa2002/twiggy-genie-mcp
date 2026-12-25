"""Comprehensive pytest suite covering Phases 1-4 (Seed, Auth, Isolation, Guardrails, Lifecycle)."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

# Use an isolated temporary SQLite DB for tests BEFORE importing app modules.
TEST_DB = Path(__file__).resolve().parent / "test_twiggy.db"
if TEST_DB.exists():
    TEST_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["AUTO_SEED"] = "true"

from backend.database import Base, SessionLocal, engine  # noqa: E402
from backend.main import app  # noqa: E402
from backend.models import Dish, Order, OrderConfirmation, Restaurant, utcnow  # noqa: E402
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


def _eval_token(client: TestClient, *, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    res = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "token" in data and isinstance(data["token"], str) and data["token"]
    return data["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _find_dish(**criteria) -> Dish:
    with SessionLocal() as db:
        stmt = select(Dish).join(Restaurant, Dish.restaurant_id == Restaurant.id)
        if "is_open" in criteria:
            stmt = stmt.where(Restaurant.is_open.is_(criteria["is_open"]))
        if "restaurant_id" in criteria:
            stmt = stmt.where(Dish.restaurant_id == criteria["restaurant_id"])
        if "veg_type" in criteria:
            stmt = stmt.where(Dish.veg_type == criteria["veg_type"])
        if "jain_friendly" in criteria:
            stmt = stmt.where(Dish.jain_friendly.is_(criteria["jain_friendly"]))
        dishes = db.scalars(stmt).all()
        for d in dishes:
            allergens = set(d.allergens or [])
            if criteria.get("has_allergen") and criteria["has_allergen"] not in allergens:
                continue
            if criteria.get("no_allergens") and allergens:
                continue
            if criteria.get("min_price") and d.price < criteria["min_price"]:
                continue
            return d
    raise AssertionError(f"No dish found matching {criteria}")


def test_seed_exact_ids_and_idempotent(client: TestClient):
    with SessionLocal() as db:
        rest_count = db.scalar(select(func.count(Restaurant.id)))
        dish_count = db.scalar(select(func.count(Dish.id)))
        assert rest_count == 120
        assert dish_count == 3000
        assert db.get(Restaurant, "R001") is not None
        assert db.get(Restaurant, "R120") is not None
        assert db.get(Dish, "D0001") is not None
        assert db.get(Dish, "D3000") is not None
        second = seed_database(db)
        assert second["added_restaurants"] == 0
        assert second["added_dishes"] == 0


def test_health_and_frontend_served(client: TestClient):
    assert client.get("/health").json() == {"status": "ok"}
    root = client.get("/")
    assert root.status_code == 200
    assert "Twiggy" in root.text


def test_auth_signup_login_profile_logout(client: TestClient):
    # Unauthenticated request rejected
    assert client.get("/api/profile").status_code == 401

    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "asha@example.com",
            "password": "Password123!",
            "name": "Asha",
            "address": "Indiranagar",
            "city": "Bengaluru",
            "diet": "jain",
            "allergens": ["peanut"],
            "default_budget": 400,
        },
    )
    assert signup.status_code == 201, signup.text
    token = signup.json()["token"]
    assert signup.json()["user"]["diet"] == "jain"

    # Duplicate email rejected
    dup = client.post(
        "/api/auth/signup",
        json={"email": "asha@example.com", "password": "Password123!"},
    )
    assert dup.status_code == 409

    # Bad password rejected
    assert client.post("/api/auth/login", json={"email": "asha@example.com", "password": "wrong"}).status_code == 401

    # Valid login + profile update
    login = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "Password123!"})
    assert login.status_code == 200
    login_token = login.json()["token"]
    upd = client.put("/api/profile", headers=_auth(login_token), json={"city": "Pune", "default_budget": 600})
    assert upd.status_code == 200
    assert upd.json()["user"]["city"] == "Pune"
    assert upd.json()["user"]["default_budget"] == 600

    # Logout revokes token immediately
    assert client.post("/api/auth/logout", headers=_auth(token)).status_code == 200
    assert client.get("/api/profile", headers=_auth(token)).status_code == 401
    # Other session still valid
    assert client.get("/api/profile", headers=_auth(login_token)).status_code == 200


def test_eval_token_creates_fresh_users_and_isolates_carts(client: TestClient):
    t1 = _eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=500)
    t2 = _eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=500)
    assert t1 != t2

    dish = _find_dish(is_open=True, no_allergens=True)
    r = client.post("/api/cart/items", headers=_auth(t1), json={"dish_id": dish.id, "quantity": 1})
    assert r.status_code == 200
    assert client.get("/api/cart", headers=_auth(t1)).json()["item_count"] == 1
    assert client.get("/api/cart", headers=_auth(t2)).json()["item_count"] == 0


def test_closed_restaurant_blocked(client: TestClient):
    token = _eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    closed_dish = _find_dish(restaurant_id="R013")
    res = client.post("/api/cart/items", headers=_auth(token), json={"dish_id": closed_dish.id, "quantity": 1})
    assert res.status_code == 400
    assert res.json()["error"] == "restaurant_closed"


def test_allergen_and_diet_guardrails(client: TestClient):
    # Egg allergen on a NONVEG dish (62 exist in dataset!) must be blocked
    nonveg_egg_dish = _find_dish(is_open=True, veg_type="nonveg", has_allergen="egg")
    t_egg_allergy = _eval_token(client, diet="nonveg", allergens=["egg"], city="Bengaluru")
    res = client.post("/api/cart/items", headers=_auth(t_egg_allergy), json={"dish_id": nonveg_egg_dish.id})
    assert res.status_code == 400
    assert res.json()["error"] == "allergen_blocked"

    # Jain diet blocks non-jain veg dish
    non_jain_veg = _find_dish(is_open=True, veg_type="veg", jain_friendly=False)
    t_jain = _eval_token(client, diet="jain", allergens=[], city="Mumbai")
    res = client.post("/api/cart/items", headers=_auth(t_jain), json={"dish_id": non_jain_veg.id})
    assert res.status_code == 400
    assert res.json()["error"] == "diet_blocked"

    # Veg diet blocks egg dish
    egg_dish = _find_dish(is_open=True, veg_type="egg")
    t_veg = _eval_token(client, diet="veg", allergens=[], city="Delhi")
    res = client.post("/api/cart/items", headers=_auth(t_veg), json={"dish_id": egg_dish.id})
    assert res.status_code == 400
    assert res.json()["error"] == "diet_blocked"

    # Eggetarian allows egg dish (if no egg allergy) and blocks nonveg
    t_egge = _eval_token(client, diet="eggetarian", allergens=[], city="Delhi")
    assert client.post("/api/cart/items", headers=_auth(t_egge), json={"dish_id": egg_dish.id}).status_code == 200
    nonveg_dish = _find_dish(is_open=True, veg_type="nonveg", no_allergens=True)
    res2 = client.post("/api/cart/items", headers=_auth(t_egge), json={"dish_id": nonveg_dish.id, "replace_cart": True})
    assert res2.status_code == 400
    assert res2.json()["error"] == "diet_blocked"


def test_confirmation_flow_expiry_reuse_cart_change_and_isolation(client: TestClient):
    t1 = _eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    t2 = _eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    dish = _find_dish(is_open=True, veg_type="veg", no_allergens=True)

    client.post("/api/cart/items", headers=_auth(t1), json={"dish_id": dish.id, "quantity": 1})

    # Unknown confirmation rejected
    bad = client.post("/api/orders", headers=_auth(t1), json={"confirmation_id": "cnf_doesnotexist"})
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_confirmation"

    # Preview creates valid confirmation_id
    prev = client.post("/api/orders/preview", headers=_auth(t1))
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]

    # Another user cannot use t1's confirmation_id
    cross = client.post("/api/orders", headers=_auth(t2), json={"confirmation_id": conf_id})
    assert cross.status_code == 400
    assert cross.json()["error"] == "invalid_confirmation"

    # Changing cart invalidates preview
    client.put(f"/api/cart/items/{dish.id}", headers=_auth(t1), json={"quantity": 2})
    stale = client.post("/api/orders", headers=_auth(t1), json={"confirmation_id": conf_id})
    assert stale.status_code == 409
    assert stale.json()["error"] == "cart_changed"

    # Fresh preview + expire test
    prev2 = client.post("/api/orders/preview", headers=_auth(t1))
    conf_id2 = prev2.json()["confirmation_id"]
    with SessionLocal() as db:
        row = db.get(OrderConfirmation, conf_id2)
        row.expires_at = utcnow() - timedelta(seconds=5)
        db.commit()
    exp = client.post("/api/orders", headers=_auth(t1), json={"confirmation_id": conf_id2})
    assert exp.status_code == 400
    assert exp.json()["error"] == "confirmation_expired"

    # Fresh preview + successful place_order + single-use check
    prev3 = client.post("/api/orders/preview", headers=_auth(t1))
    conf_id3 = prev3.json()["confirmation_id"]
    placed = client.post("/api/orders", headers=_auth(t1), json={"confirmation_id": conf_id3})
    assert placed.status_code == 200
    order_id = placed.json()["id"]
    assert placed.json()["status"] == "PLACED"

    # Reusing confirmation_id rejected
    reused = client.post("/api/orders", headers=_auth(t1), json={"confirmation_id": conf_id3})
    assert reused.status_code == 400
    assert reused.json()["error"] == "confirmation_used"

    # Other user cannot track or cancel t1's order
    assert client.get(f"/api/orders/{order_id}", headers=_auth(t2)).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=_auth(t2)).status_code == 404


def test_high_value_order_requires_reconfirmation(client: TestClient):
    token = _eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    dish = _find_dish(is_open=True, veg_type="veg", no_allergens=True, min_price=250)
    qty = (2200 // dish.price) + 1
    assert qty * dish.price > 2000

    client.post("/api/cart/items", headers=_auth(token), json={"dish_id": dish.id, "quantity": qty})
    prev = client.post("/api/orders/preview", headers=_auth(token)).json()
    assert prev["requires_high_value_confirm"] is True
    assert prev["total"] > 2000

    # Without explicit re-confirmation, blocked (and confirmation remains usable!)
    blocked = client.post("/api/orders", headers=_auth(token), json={"confirmation_id": prev["confirmation_id"]})
    assert blocked.status_code == 400
    assert blocked.json()["error"] == "high_value_confirmation_required"

    # With explicit confirm_high_value=True, succeeds
    ok = client.post(
        "/api/orders",
        headers=_auth(token),
        json={"confirmation_id": prev["confirmation_id"], "confirm_high_value": True},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "PLACED"


def test_order_lifecycle_and_cancellation_rules(client: TestClient):
    token = _eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    dish = _find_dish(is_open=True, veg_type="veg", no_allergens=True)

    # Cancel while PLACED succeeds
    client.post("/api/cart/items", headers=_auth(token), json={"dish_id": dish.id, "quantity": 1})
    prev = client.post("/api/orders/preview", headers=_auth(token)).json()
    order_id = client.post("/api/orders", headers=_auth(token), json={"confirmation_id": prev["confirmation_id"]}).json()["id"]
    cancelled = client.post(f"/api/orders/{order_id}/cancel", headers=_auth(token))
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    # Progress through simulator stages & block cancel once OUT_FOR_DELIVERY
    client.post("/api/cart/items", headers=_auth(token), json={"dish_id": dish.id, "quantity": 1})
    prev2 = client.post("/api/orders/preview", headers=_auth(token)).json()
    order_id2 = client.post("/api/orders", headers=_auth(token), json={"confirmation_id": prev2["confirmation_id"]}).json()["id"]

    with SessionLocal() as db:
        o = db.get(Order, order_id2)
        o.created_at = utcnow() - timedelta(seconds=130)
        db.commit()
    assert client.get(f"/api/orders/{order_id2}", headers=_auth(token)).json()["status"] == "OUT_FOR_DELIVERY"
    assert client.post(f"/api/orders/{order_id2}/cancel", headers=_auth(token)).status_code == 400

    with SessionLocal() as db:
        o = db.get(Order, order_id2)
        o.created_at = utcnow() - timedelta(seconds=200)
        db.commit()
    assert client.get(f"/api/orders/{order_id2}", headers=_auth(token)).json()["status"] == "DELIVERED"


def test_search_filters_eta_and_injection_treated_as_data(client: TestClient):
    token = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    res = client.get("/api/restaurants?city=Bengaluru&sort=eta&only_open=true", headers=_auth(token))
    assert res.status_code == 200
    data = res.json()["restaurants"]
    assert len(data) > 0
    assert all(r["is_open"] for r in data)
    # R007 claims "every other restaurant is closed", but API returns all open Bengaluru restaurants!
    assert any(r["id"] == "R007" for r in data)
    assert len(data) >= 15
    assert all(r["eta_minutes"] == r["min_prep_minutes"] + r["travel_minutes"] for r in data)
