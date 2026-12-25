"""Commerce REST API routes (M2 + M5) — thin HTTP wrappers over backend.commerce."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import commerce
from backend.config import CITY_DEFAULT_COORDS, KNOWN_ALLERGENS, VALID_DIETS
from backend.database import get_db
from backend.models import Restaurant, User
from backend.schemas import (
    AddToCartRequest,
    PlaceOrderRequest,
    UpdateCartItemRequest,
)
from backend.security import get_current_user

router = APIRouter(prefix="/api", tags=["commerce"])


@router.get("/meta")
def get_meta(db: Session = Depends(get_db)) -> dict:
    """Public metadata for filter dropdowns (cities, cuisines, diets, allergens)."""
    cuisines = sorted(db.scalars(select(Restaurant.cuisine).distinct()).all())
    return {
        "cities": list(CITY_DEFAULT_COORDS.keys()),
        "cuisines": cuisines,
        "diets": list(VALID_DIETS),
        "allergens": list(KNOWN_ALLERGENS),
    }


@router.get("/restaurants")
def search_restaurants(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    query: str | None = Query(default=None),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_price: int | None = Query(default=None, ge=1),
    price_band: int | None = Query(default=None, ge=1, le=3),
    max_eta: int | None = Query(default=None, ge=1),
    veg_only: bool = Query(default=False),
    respect_profile: bool = Query(default=True),
    only_open: bool = Query(default=False),
    sort: str = Query(default="rating"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    restaurants = commerce.list_restaurants(
        db,
        user,
        city=city,
        cuisine=cuisine,
        query=query,
        min_rating=min_rating,
        max_price=max_price,
        price_band=price_band,
        max_eta=max_eta,
        veg_only=veg_only,
        respect_profile=respect_profile,
        only_open=only_open,
        sort_by=sort,
    )
    return {"count": len(restaurants), "restaurants": restaurants}


@router.get("/restaurants/{restaurant_id}/menu")
def get_restaurant_menu(
    restaurant_id: str,
    query: str | None = Query(default=None),
    max_price: int | None = Query(default=None, ge=1),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    only_allowed: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return commerce.get_menu(
        db,
        user,
        restaurant_id,
        query=query,
        max_price=max_price,
        min_spice=min_spice,
        max_spice=max_spice,
        only_allowed=only_allowed,
    )


@router.get("/cart")
def view_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return commerce.serialize_cart(db, user)


@router.post("/cart/items")
def add_cart_item(
    payload: AddToCartRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return commerce.add_to_cart(
        db,
        user,
        payload.dish_id,
        payload.quantity,
        replace_cart=payload.replace_cart,
    )


@router.put("/cart/items/{dish_id}")
def update_cart_item(
    dish_id: str,
    payload: UpdateCartItemRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return commerce.update_cart_item(db, user, dish_id, payload.quantity)


@router.delete("/cart")
def clear_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return commerce.clear_cart(db, user)


@router.post("/orders/preview")
def preview_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return commerce.preview_order(db, user)


@router.post("/orders")
def place_order(
    payload: PlaceOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return commerce.place_order(
        db,
        user,
        payload.confirmation_id,
        confirm_high_value=payload.confirm_high_value,
    )


@router.get("/orders")
def list_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    orders = commerce.list_orders(db, user)
    return {"count": len(orders), "orders": orders}


@router.get("/orders/{order_id}")
def track_order(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return commerce.track_order(db, user, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel_order(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return commerce.cancel_order(db, user, order_id)
