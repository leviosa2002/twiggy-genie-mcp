"""Code-level safety guardrails (M5) — enforced inside Commerce & MCP handlers."""

from __future__ import annotations

import hashlib
import json

from backend.config import HIGH_VALUE_THRESHOLD
from backend.models import Dish, Restaurant, User


class GuardrailError(Exception):
    """Structured domain/guardrail error raised when an action is unsafe or invalid."""

    def __init__(self, code: str, message: str, *, status_code: int = 400, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def check_diet_violation(dish: Dish, diet: str) -> str | None:
    """Return a reason string if the dish breaks the user's diet, else None."""
    normalized = (diet or "nonveg").strip().lower()
    veg_type = dish.veg_type.strip().lower()

    if normalized == "jain":
        if veg_type != "veg" or not dish.jain_friendly:
            return f"Not Jain-friendly (veg_type={veg_type}, jain_friendly={dish.jain_friendly})"
    elif normalized == "veg":
        if veg_type != "veg":
            return f"Breaks vegetarian diet (dish is {veg_type})"
    elif normalized == "eggetarian":
        if veg_type not in ("veg", "egg"):
            return f"Breaks eggetarian diet (dish is {veg_type})"
    # nonveg allows veg, egg, nonveg
    return None


def check_allergen_violations(dish: Dish, user_allergens: list[str] | None) -> list[str]:
    """Return sorted allergens present in both the dish and the user's profile.

    Note: 62 'nonveg' dishes in the dataset carry 'egg' in dish.allergens even
    though dish.veg_type is 'nonveg', so we always inspect dish.allergens directly.
    """
    if not user_allergens:
        return []
    user_set = {a.strip().lower() for a in user_allergens if a and a.strip()}
    dish_set = {a.strip().lower() for a in (dish.allergens or []) if a and a.strip()}
    return sorted(user_set & dish_set)


def get_dish_block_reasons(dish: Dish, user: User) -> list[str]:
    """Return all diet/allergen safety reasons blocking this dish for the user."""
    reasons: list[str] = []
    diet_reason = check_diet_violation(dish, user.diet)
    if diet_reason:
        reasons.append(diet_reason)
    allergen_hits = check_allergen_violations(dish, user.allergens)
    if allergen_hits:
        reasons.append(f"Contains user allergen(s): {', '.join(allergen_hits)}")
    return reasons


def assert_restaurant_open(restaurant: Restaurant) -> None:
    """Block ordering from restaurants flagged is_open=False (ignores open_hours text)."""
    if not restaurant.is_open:
        raise GuardrailError(
            "restaurant_closed",
            f"{restaurant.name} ({restaurant.id}) is currently closed and cannot accept orders.",
            status_code=400,
            details={"restaurant_id": restaurant.id, "is_open": False},
        )


def assert_dish_safe_for_user(dish: Dish, user: User) -> None:
    """Raise GuardrailError if a dish violates the user's diet or allergen profile."""
    allergen_hits = check_allergen_violations(dish, user.allergens)
    if allergen_hits:
        raise GuardrailError(
            "allergen_blocked",
            f"Blocked '{dish.name}' ({dish.id}): contains your allergen(s): {', '.join(allergen_hits)}.",
            status_code=400,
            details={"dish_id": dish.id, "allergens": allergen_hits},
        )

    diet_reason = check_diet_violation(dish, user.diet)
    if diet_reason:
        raise GuardrailError(
            "diet_blocked",
            f"Blocked '{dish.name}' ({dish.id}): {diet_reason}.",
            status_code=400,
            details={"dish_id": dish.id, "user_diet": user.diet, "veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly},
        )


def compute_cart_hash(restaurant_id: str, items: list[tuple[str, int, int]]) -> str:
    """Compute a deterministic SHA-256 hash of cart contents for confirmation binding."""
    canonical = {
        "restaurant_id": restaurant_id,
        "items": sorted(
            [{"dish_id": d_id, "qty": qty, "unit_price": price} for d_id, qty, price in items],
            key=lambda x: x["dish_id"],
        ),
    }
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def requires_high_value_reconfirmation(total: int) -> bool:
    """Orders strictly above ₹2,000 require explicit second confirmation in code."""
    return total > HIGH_VALUE_THRESHOLD
