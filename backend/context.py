"""G2 Preference Memory + Bonus Time-of-Day & Live Weather Suggestions."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.models import Order, User

_IST = timezone(timedelta(hours=5, minutes=30))

# Simple in-memory TTL cache for Open-Meteo weather (avoids repeated external hits)
_WEATHER_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_WEATHER_TTL_SECONDS = 900

_WMO_CODES = {
    0: "Clear sky",
    1: "Mostly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Foggy",
    48: "Foggy",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    80: "Rain showers",
    81: "Heavy showers",
    95: "Thunderstorm",
}


def get_time_of_day_context() -> dict[str, str]:
    """Return current IST time-of-day meal slot and mood."""
    now_ist = datetime.now(_IST)
    hour = now_ist.hour
    if 5 <= hour < 11:
        return {"slot": "morning", "label": "Morning · Breakfast", "time_ist": now_ist.strftime("%I:%M %p IST")}
    if 11 <= hour < 16:
        return {"slot": "lunch", "label": "Afternoon · Lunch", "time_ist": now_ist.strftime("%I:%M %p IST")}
    if 16 <= hour < 19:
        return {"slot": "evening", "label": "Evening · Snacks", "time_ist": now_ist.strftime("%I:%M %p IST")}
    if 19 <= hour < 23:
        return {"slot": "dinner", "label": "Night · Dinner", "time_ist": now_ist.strftime("%I:%M %p IST")}
    return {"slot": "late_night", "label": "Late Night · Cravings", "time_ist": now_ist.strftime("%I:%M %p IST")}


def fetch_city_weather(city: str, lat: float, lng: float) -> dict[str, Any] | None:
    """Fetch live weather from free Open-Meteo API (no key required) with graceful fallback."""
    now_ts = datetime.now(timezone.utc).timestamp()
    cached = _WEATHER_CACHE.get(city)
    if cached and (now_ts - cached[0]) < _WEATHER_TTL_SECONDS:
        return cached[1]

    try:
        resp = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={"latitude": lat, "longitude": lng, "current": "temperature_2m,weather_code"},
            timeout=2.5,
        )
        if resp.status_code != 200:
            return None
        current = (resp.json() or {}).get("current") or {}
        temp = current.get("temperature_2m")
        code = int(current.get("weather_code", 0))
        if temp is None:
            return None
        weather = {
            "temp_c": round(float(temp)),
            "condition": _WMO_CODES.get(code, "Mild"),
            "is_rainy": code >= 51,
            "is_hot": float(temp) >= 32.0,
            "is_cool": float(temp) <= 21.0,
        }
        _WEATHER_CACHE[city] = (now_ts, weather)
        return weather
    except Exception:
        return None


def build_preference_memory(db: Session, user: User, max_items: int = 3) -> dict[str, Any]:
    """G2: Summarize the user's past non-cancelled orders for personalized Genie suggestions."""
    stmt = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.user_id == user.id, Order.status != "CANCELLED")
        .order_by(Order.created_at.desc())
        .limit(25)
    )
    orders = db.scalars(stmt).all()
    if not orders:
        return {"order_count": 0, "top_restaurants": [], "top_dishes": [], "avg_total": None}

    rest_counts: Counter[tuple[str, str]] = Counter()
    dish_counts: Counter[tuple[str, str, str]] = Counter()
    totals: list[int] = []
    for o in orders:
        rest_counts[(o.restaurant_id, o.restaurant_name)] += 1
        totals.append(o.total)
        for it in o.items:
            dish_counts[(it.dish_id, it.name, o.restaurant_name)] += it.quantity

    top_rests = [
        {"restaurant_id": rid, "name": rname, "orders": cnt}
        for (rid, rname), cnt in rest_counts.most_common(max_items)
    ]
    top_dishes = [
        {"dish_id": did, "name": dname, "restaurant": rname, "qty": cnt}
        for (did, dname, rname), cnt in dish_counts.most_common(max_items)
    ]
    return {
        "order_count": len(orders),
        "top_restaurants": top_rests,
        "top_dishes": top_dishes,
        "avg_total": round(sum(totals) / len(totals)),
    }


def build_smart_suggestions(db: Session, user: User) -> dict[str, Any]:
    """Combine time-of-day, live weather, and G2 order memory into clickable prompt suggestions."""
    tod = get_time_of_day_context()
    weather = fetch_city_weather(user.city, user.lat, user.lng)
    memory = build_preference_memory(db, user)

    prompts: list[dict[str, str]] = []
    if memory["top_dishes"]:
        fav = memory["top_dishes"][0]
        prompts.append(
            {
                "label": f"Your usual: {fav['name']}",
                "prompt": f"Order my usual {fav['name']} ({fav['dish_id']}) from {fav['restaurant']}",
            }
        )

    if weather and weather.get("is_rainy"):
        prompts.append(
            {
                "label": f"Rainy ({weather['temp_c']}°C): warm street food",
                "prompt": f"It's rainy in {user.city}, suggest something warm and spicy under {user.default_budget}",
            }
        )
    elif weather and weather.get("is_hot"):
        prompts.append(
            {
                "label": f"Hot ({weather['temp_c']}°C): light & cool",
                "prompt": f"It's hot in {user.city}, suggest something light or a dessert under {user.default_budget}",
            }
        )

    slot_map = {
        "morning": ("South Indian breakfast", f"Light breakfast under {min(300, user.default_budget)}"),
        "lunch": ("Quick lunch under ₹300", "order something spicy under 300 that arrives in 30 minutes"),
        "evening": ("Evening snack", f"Evening street food snack under {min(250, user.default_budget)}"),
        "dinner": ("Cozy dinner", f"Recommend a top-rated dinner under {user.default_budget}"),
        "late_night": ("Late-night bite", f"Quick late-night bite under {user.default_budget}"),
    }
    label, prompt = slot_map[tod["slot"]]
    prompts.append({"label": label, "prompt": prompt})
    prompts.append({"label": "Try in Hinglish", "prompt": "bhai 300 ke andar spicy veg la do"})

    return {
        "time_of_day": tod,
        "weather": weather,
        "memory": memory,
        "suggestions": prompts[:4],
    }
