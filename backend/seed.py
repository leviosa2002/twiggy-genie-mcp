"""Idempotent database seeder preserving exact dataset IDs (R001-R120, D0001-D3000)."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from backend.config import (
    CITY_DEFAULT_COORDS,
    DATASET_DIR,
    DEMO_USER_EMAIL,
    DEMO_USER_PASSWORD,
)
from backend.database import Base, SessionLocal, engine
from backend.models import Dish, Restaurant, User
from backend.security import hash_password

_BULK_CHUNK_SIZE = 500


def seed_database(db: Session, *, create_demo_user: bool = True) -> dict[str, int]:
    """Load restaurants.json, dishes.json, and an optional demo user idempotently using bulk inserts."""
    total_restaurants = db.scalar(select(func.count(Restaurant.id))) or 0
    total_dishes = db.scalar(select(func.count(Dish.id))) or 0

    added_restaurants = 0
    added_dishes = 0

    # Fast path on subsequent Render cold starts: skip loading JSON / fetching 3,000 IDs if already seeded.
    if total_restaurants < 120 or total_dishes < 3000:
        restaurants_data = json.loads((DATASET_DIR / "restaurants.json").read_text(encoding="utf-8"))
        dishes_data = json.loads((DATASET_DIR / "dishes.json").read_text(encoding="utf-8"))

        existing_rest_ids = set(db.scalars(select(Restaurant.id)).all())
        new_rests = [
            {
                "id": r["id"],
                "name": r["name"],
                "city": r["city"],
                "cuisine": r["cuisine"],
                "description": r.get("description", ""),
                "lat": float(r["lat"]),
                "lng": float(r["lng"]),
                "rating": float(r["rating"]),
                "open_hours": r["open_hours"],
                "is_open": bool(r["is_open"]),
                "price_band": int(r["price_band"]),
            }
            for r in restaurants_data
            if r["id"] not in existing_rest_ids
        ]
        if new_rests:
            db.execute(insert(Restaurant).values(new_rests))
            db.flush()
            added_restaurants = len(new_rests)

        existing_dish_ids = set(db.scalars(select(Dish.id)).all())
        new_dishes = [
            {
                "id": d["id"],
                "restaurant_id": d["restaurant_id"],
                "name": d["name"],
                "veg_type": d["veg_type"],
                "jain_friendly": bool(d["jain_friendly"]),
                "spice_level": int(d["spice_level"]),
                "allergens": list(d.get("allergens") or []),
                "price": int(d["price"]),
                "prep_minutes": int(d["prep_minutes"]),
                "rating": float(d["rating"]),
            }
            for d in dishes_data
            if d["id"] not in existing_dish_ids
        ]
        # Multi-row VALUES INSERT keeps Neon Postgres seeding to ~6 SQL statements (~1-2s) even on pg8000.
        for i in range(0, len(new_dishes), _BULK_CHUNK_SIZE):
            db.execute(insert(Dish).values(new_dishes[i : i + _BULK_CHUNK_SIZE]))
        added_dishes = len(new_dishes)

    added_demo = 0
    if create_demo_user:
        demo = db.scalars(select(User).where(User.email == DEMO_USER_EMAIL)).first()
        if not demo:
            lat, lng = CITY_DEFAULT_COORDS["Bengaluru"]
            db.add(
                User(
                    id=str(uuid.uuid4()),
                    email=DEMO_USER_EMAIL,
                    password_hash=hash_password(DEMO_USER_PASSWORD),
                    name="Demo Diner",
                    address="MG Road, Indiranagar, Bengaluru",
                    city="Bengaluru",
                    lat=lat,
                    lng=lng,
                    diet="veg",
                    allergens=["peanut"],
                    default_budget=500,
                    is_eval_user=False,
                )
            )
            added_demo = 1

    db.commit()

    total_restaurants = db.scalar(select(func.count(Restaurant.id))) or 0
    total_dishes = db.scalar(select(func.count(Dish.id))) or 0
    return {
        "added_restaurants": added_restaurants,
        "added_dishes": added_dishes,
        "added_demo_user": added_demo,
        "total_restaurants": total_restaurants,
        "total_dishes": total_dishes,
    }


def init_and_seed() -> dict[str, int]:
    """Create tables if missing and seed dataset idempotently with clear progress logs."""
    print("  -> Running Base.metadata.create_all...", flush=True)
    Base.metadata.create_all(bind=engine)
    print("  -> Tables ready. Checking seed rows...", flush=True)
    with SessionLocal() as db:
        return seed_database(db)


if __name__ == "__main__":
    result = init_and_seed()
    print(f"Seed complete: {result}")
