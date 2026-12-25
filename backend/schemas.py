"""Pydantic v2 schemas for Auth, Profile, Commerce API, and Guardrails."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from backend.config import CITY_DEFAULT_COORDS, MAX_ITEM_QUANTITY, VALID_DIETS


def _normalize_diet(value: str) -> str:
    cleaned = value.strip().lower().replace("-", "").replace("_", "")
    if cleaned not in VALID_DIETS:
        raise ValueError(f"diet must be one of: {', '.join(VALID_DIETS)}")
    return cleaned


def _normalize_allergens(values: list[str] | None) -> list[str]:
    if not values:
        return []
    seen: list[str] = []
    for item in values:
        cleaned = item.strip().lower().replace(" ", "_").replace("-", "_")
        # Accept common plural spellings gently
        aliases = {
            "peanuts": "peanut",
            "nuts": "tree_nut",
            "tree_nuts": "tree_nut",
            "treenut": "tree_nut",
            "treenuts": "tree_nut",
            "eggs": "egg",
            "shell_fish": "shellfish",
            "milk": "dairy",
        }
        cleaned = aliases.get(cleaned, cleaned)
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _normalize_city(value: str) -> str:
    cleaned = value.strip()
    for city in CITY_DEFAULT_COORDS:
        if city.lower() == cleaned.lower():
            return city
    return cleaned or "Bengaluru"


class SignupRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=6, max_length=128)
    name: str = Field(default="Twiggy User", min_length=1, max_length=120)
    address: str = Field(default="City Center", min_length=1, max_length=300)
    city: str = Field(default="Bengaluru")
    diet: str = Field(default="veg")
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = Field(default=500, ge=50, le=50000)

    _norm_diet = field_validator("diet")(_normalize_diet)
    _norm_allergens = field_validator("allergens")(_normalize_allergens)
    _norm_city = field_validator("city")(_normalize_city)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        email = v.strip().lower()
        if "@" not in email or "." not in email.split("@")[-1]:
            raise ValueError("Please enter a valid email address")
        return email


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        return v.strip().lower()


class EvalTokenRequest(BaseModel):
    """Exact contract for POST /api/eval/token."""

    diet: str = Field(default="veg")
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(default="Bengaluru")
    budget: int = Field(default=500, ge=1, le=100000)
    address: str | None = None
    lat: float | None = None
    lng: float | None = None

    _norm_diet = field_validator("diet")(_normalize_diet)
    _norm_allergens = field_validator("allergens")(_normalize_allergens)
    _norm_city = field_validator("city")(_normalize_city)


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, min_length=1, max_length=300)
    city: str | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(default=None, ge=50, le=50000)

    @field_validator("diet")
    @classmethod
    def _opt_diet(cls, v: str | None) -> str | None:
        return None if v is None else _normalize_diet(v)

    @field_validator("allergens")
    @classmethod
    def _opt_allergens(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else _normalize_allergens(v)

    @field_validator("city")
    @classmethod
    def _opt_city(cls, v: str | None) -> str | None:
        return None if v is None else _normalize_city(v)


class AddToCartRequest(BaseModel):
    dish_id: str = Field(..., min_length=2, max_length=16)
    quantity: int = Field(default=1, ge=1, le=MAX_ITEM_QUANTITY)
    replace_cart: bool = Field(default=False)


class UpdateCartItemRequest(BaseModel):
    quantity: int = Field(..., ge=0, le=MAX_ITEM_QUANTITY)


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(..., min_length=4, max_length=64)
    confirm_high_value: bool = Field(default=False)
