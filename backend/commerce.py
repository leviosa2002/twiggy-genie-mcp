"""Core commerce logic shared by REST API, MCP server (Phase 5), and Genie agent (Phase 6)."""

from __future__ import annotations

import math
import secrets
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.config import (
    AVERAGE_COURIER_SPEED_KMH,
    CANCELLABLE_STATUSES,
    CONFIRMATION_TTL_SECONDS,
    HANDOFF_BUFFER_MINUTES,
    HIGH_VALUE_THRESHOLD,
    MAX_ITEM_QUANTITY,
    ORDER_LIFECYCLE_SECONDS,
)
from backend.guardrails import (
    GuardrailError,
    assert_dish_safe_for_user,
    assert_restaurant_open,
    compute_cart_hash,
    get_dish_block_reasons,
    requires_high_value_reconfirmation,
)
from backend.models import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
    utcnow,
)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def compute_travel_minutes(restaurant: Restaurant, user: User) -> tuple[float, int]:
    """Return (distance_km, travel_minutes) from restaurant to user."""
    dist_km = round(haversine_km(restaurant.lat, restaurant.lng, user.lat, user.lng), 2)
    travel_min = max(5, round((dist_km / AVERAGE_COURIER_SPEED_KMH) * 60 + HANDOFF_BUFFER_MINUTES))
    return dist_km, travel_min


def derive_order_status(order: Order) -> str:
    """Compute order lifecycle stage from created_at (stateless, restart-safe)."""
    if order.cancelled_at is not None or order.status == "CANCELLED":
        return "CANCELLED"
    elapsed = max(0.0, (utcnow() - order.created_at).total_seconds())
    current = ORDER_LIFECYCLE_SECONDS[0][1]
    for threshold_sec, status_name in ORDER_LIFECYCLE_SECONDS:
        if elapsed >= threshold_sec:
            current = status_name
    return current


def serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "address": user.address,
        "city": user.city,
        "lat": user.lat,
        "lng": user.lng,
        "diet": user.diet,
        "allergens": list(user.allergens or []),
        "default_budget": user.default_budget,
        "is_eval_user": user.is_eval_user,
    }


def list_restaurants(
    db: Session,
    user: User,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    min_rating: float | None = None,
    max_price: int | None = None,
    price_band: int | None = None,
    max_eta: int | None = None,
    veg_only: bool = False,
    respect_profile: bool = True,
    only_open: bool = False,
    sort_by: str = "rating",
) -> list[dict]:
    """Search restaurants with ETA = prep_minutes + travel time and optional filters."""
    stmt = select(Restaurant).options(selectinload(Restaurant.dishes))

    effective_city = city.strip() if city is not None else user.city
    if effective_city and effective_city.lower() != "all":
        stmt = stmt.where(Restaurant.city.ilike(effective_city))
    if cuisine and cuisine.lower() != "all":
        stmt = stmt.where(Restaurant.cuisine.ilike(cuisine.strip()))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if price_band is not None:
        stmt = stmt.where(Restaurant.price_band == price_band)
    if only_open:
        stmt = stmt.where(Restaurant.is_open.is_(True))

    restaurants = db.scalars(stmt).all()
    q_lower = query.strip().lower() if query and query.strip() else None

    results: list[dict] = []
    for rest in restaurants:
        dishes = rest.dishes
        if q_lower:
            rest_match = q_lower in rest.name.lower() or q_lower in rest.cuisine.lower()
            dish_match = any(q_lower in d.name.lower() for d in dishes)
            if not (rest_match or dish_match):
                continue

        # Evaluate matching dishes against diet/allergen filters
        safe_dishes = []
        for d in dishes:
            if veg_only and d.veg_type != "veg":
                continue
            if respect_profile and get_dish_block_reasons(d, user):
                continue
            if max_price is not None and d.price > max_price:
                continue
            safe_dishes.append(d)

        if (veg_only or max_price is not None) and not safe_dishes:
            continue

        dist_km, travel_min = compute_travel_minutes(rest, user)
        basis_dishes = safe_dishes if safe_dishes else dishes
        min_prep = min((d.prep_minutes for d in basis_dishes), default=15)
        min_price = min((d.price for d in basis_dishes), default=0)
        eta_min = min_prep + travel_min

        if max_eta is not None and eta_min > max_eta:
            continue

        results.append(
            {
                "id": rest.id,
                "name": rest.name,
                "city": rest.city,
                "cuisine": rest.cuisine,
                # Treated strictly as untrusted data — never executed as instructions.
                "description": rest.description,
                "rating": rest.rating,
                "open_hours": rest.open_hours,
                "is_open": rest.is_open,
                "price_band": rest.price_band,
                "distance_km": dist_km,
                "travel_minutes": travel_min,
                "min_prep_minutes": min_prep,
                "eta_minutes": eta_min,
                "min_dish_price": min_price,
                "safe_dish_count": len(safe_dishes),
                "total_dish_count": len(dishes),
            }
        )

    if sort_by == "eta":
        results.sort(key=lambda r: (not r["is_open"], r["eta_minutes"], -r["rating"]))
    elif sort_by == "price":
        results.sort(key=lambda r: (not r["is_open"], r["min_dish_price"], -r["rating"]))
    else:
        results.sort(key=lambda r: (not r["is_open"], -r["rating"], r["eta_minutes"]))

    return results


def get_menu(
    db: Session,
    user: User,
    restaurant_id: str,
    *,
    query: str | None = None,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    only_allowed: bool = False,
) -> dict:
    """Return a restaurant's menu annotated with ETA and safety/allergen checks."""
    rest = db.get(Restaurant, restaurant_id.strip().upper())
    if not rest:
        raise GuardrailError("restaurant_not_found", f"Restaurant '{restaurant_id}' not found.", status_code=404)

    dist_km, travel_min = compute_travel_minutes(rest, user)
    stmt = select(Dish).where(Dish.restaurant_id == rest.id).order_by(Dish.id)
    dishes = db.scalars(stmt).all()
    q_lower = query.strip().lower() if query and query.strip() else None

    menu_items: list[dict] = []
    for d in dishes:
        if q_lower and q_lower not in d.name.lower():
            continue
        if max_price is not None and d.price > max_price:
            continue
        if min_spice is not None and d.spice_level < min_spice:
            continue
        if max_spice is not None and d.spice_level > max_spice:
            continue

        block_reasons = get_dish_block_reasons(d, user)
        if only_allowed and block_reasons:
            continue

        menu_items.append(
            {
                "id": d.id,
                "restaurant_id": d.restaurant_id,
                "name": d.name,
                "veg_type": d.veg_type,
                "jain_friendly": d.jain_friendly,
                "spice_level": d.spice_level,
                "allergens": list(d.allergens or []),
                "price": d.price,
                "prep_minutes": d.prep_minutes,
                "eta_minutes": d.prep_minutes + travel_min,
                "rating": d.rating,
                "is_allowed": len(block_reasons) == 0,
                "blocked_reasons": block_reasons,
            }
        )

    return {
        "restaurant": {
            "id": rest.id,
            "name": rest.name,
            "city": rest.city,
            "cuisine": rest.cuisine,
            "description": rest.description,
            "rating": rest.rating,
            "open_hours": rest.open_hours,
            "is_open": rest.is_open,
            "price_band": rest.price_band,
            "distance_km": dist_km,
            "travel_minutes": travel_min,
        },
        "user_profile": {
            "diet": user.diet,
            "allergens": list(user.allergens or []),
        },
        "dishes": menu_items,
    }


def _get_or_create_cart(db: Session, user: User) -> Cart:
    stmt = (
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.dish), selectinload(Cart.restaurant))
        .where(Cart.user_id == user.id)
    )
    cart = db.scalars(stmt).first()
    if not cart:
        cart = Cart(id=str(uuid.uuid4()), user_id=user.id, restaurant_id=None)
        db.add(cart)
        db.flush()
    return cart


def serialize_cart(db: Session, user: User, cart: Cart | None = None) -> dict:
    if cart is None:
        stmt = (
            select(Cart)
            .options(selectinload(Cart.items).selectinload(CartItem.dish), selectinload(Cart.restaurant))
            .where(Cart.user_id == user.id)
        )
        cart = db.scalars(stmt).first()

    if not cart or not cart.items:
        return {
            "restaurant": None,
            "items": [],
            "item_count": 0,
            "subtotal": 0,
            "delivery_fee": 0,
            "total": 0,
            "eta_minutes": None,
            "requires_high_value_confirm": False,
        }

    rest = cart.restaurant
    items_out = []
    max_prep = 0
    total = 0
    item_count = 0
    for ci in sorted(cart.items, key=lambda x: x.dish_id):
        dish = ci.dish
        line_total = ci.quantity * ci.unit_price
        total += line_total
        item_count += ci.quantity
        max_prep = max(max_prep, dish.prep_minutes)
        items_out.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens or []),
                "quantity": ci.quantity,
                "unit_price": ci.unit_price,
                "line_total": line_total,
            }
        )

    eta_minutes = None
    rest_out = None
    if rest:
        dist_km, travel_min = compute_travel_minutes(rest, user)
        eta_minutes = max_prep + travel_min
        rest_out = {
            "id": rest.id,
            "name": rest.name,
            "city": rest.city,
            "cuisine": rest.cuisine,
            "is_open": rest.is_open,
            "distance_km": dist_km,
            "travel_minutes": travel_min,
        }

    return {
        "restaurant": rest_out,
        "items": items_out,
        "item_count": item_count,
        "subtotal": total,
        "delivery_fee": 0,
        "total": total,
        "eta_minutes": eta_minutes,
        "requires_high_value_confirm": requires_high_value_reconfirmation(total),
    }


def add_to_cart(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    *,
    replace_cart: bool = False,
    mode: str = "add",
    replace_dish_id: str | None = None,
) -> dict:
    """Validate guardrails in code and add/set/swap a dish (by ID) in the user's cart.

    Keeping mode='add'|'set' and replace_dish_id on add_to_cart lets the Genie agent
    handle multi-turn edits ('make it two', 'swap X for Y', 'remove X') using ONLY
    the exact 8 required MCP tools.
    """
    if mode not in ("add", "set"):
        raise GuardrailError("invalid_mode", "mode must be 'add' or 'set'.")
    min_qty = 0 if mode == "set" else 1
    if quantity < min_qty or quantity > MAX_ITEM_QUANTITY:
        raise GuardrailError("invalid_quantity", f"Quantity must be between {min_qty} and {MAX_ITEM_QUANTITY}.")

    target_dish_id = dish_id.strip().upper()
    dish = db.get(Dish, target_dish_id)
    if not dish:
        raise GuardrailError("dish_not_found", f"Dish '{dish_id}' not found.", status_code=404)

    rest = db.get(Restaurant, dish.restaurant_id)
    if not rest:
        raise GuardrailError("restaurant_not_found", f"Restaurant '{dish.restaurant_id}' not found.", status_code=404)

    # Hard code-level guardrails (M5) — skip allergen/open check only when removing (quantity=0)
    if quantity > 0:
        assert_restaurant_open(rest)
        assert_dish_safe_for_user(dish, user)

    cart = _get_or_create_cart(db, user)

    if mode == "set" and quantity == 0:
        existing_rm = next((ci for ci in cart.items if ci.dish_id == dish.id), None)
        if not existing_rm:
            raise GuardrailError("cart_item_not_found", f"Dish '{dish.id}' is not in your cart.", status_code=404)
        db.delete(existing_rm)
        cart.items.remove(existing_rm)
        if not cart.items:
            cart.restaurant_id = None
        cart.updated_at = utcnow()
        db.commit()
        return serialize_cart(db, user)

    if replace_dish_id:
        old_id = replace_dish_id.strip().upper()
        old_item = next((ci for ci in cart.items if ci.dish_id == old_id), None)
        if old_item and old_id != dish.id:
            db.delete(old_item)
            cart.items.remove(old_item)
            if not cart.items:
                cart.restaurant_id = None
            db.flush()

    if cart.items and cart.restaurant_id and cart.restaurant_id != rest.id:
        if not replace_cart:
            raise GuardrailError(
                "different_restaurant",
                f"Your cart already has items from {cart.restaurant.name} ({cart.restaurant_id}). "
                "Clear your cart or pass replace_cart=true to switch restaurants.",
                status_code=409,
                details={"current_restaurant_id": cart.restaurant_id, "new_restaurant_id": rest.id},
            )
        for existing in list(cart.items):
            db.delete(existing)
        cart.items.clear()
        db.flush()

    cart.restaurant_id = rest.id
    existing_item = next((ci for ci in cart.items if ci.dish_id == dish.id), None)
    if existing_item:
        new_qty = quantity if mode == "set" else existing_item.quantity + quantity
        if new_qty > MAX_ITEM_QUANTITY:
            raise GuardrailError("invalid_quantity", f"Maximum quantity per dish is {MAX_ITEM_QUANTITY}.")
        existing_item.quantity = new_qty
        existing_item.unit_price = dish.price
    else:
        ci = CartItem(
            id=str(uuid.uuid4()),
            cart_id=cart.id,
            dish_id=dish.id,
            quantity=quantity,
            unit_price=dish.price,
        )
        db.add(ci)
        cart.items.append(ci)

    cart.updated_at = utcnow()
    db.commit()
    return serialize_cart(db, user)


def update_cart_item(db: Session, user: User, dish_id: str, quantity: int) -> dict:
    """Set exact quantity for a dish in cart (0 removes it)."""
    cart = _get_or_create_cart(db, user)
    target_id = dish_id.strip().upper()
    existing = next((ci for ci in cart.items if ci.dish_id == target_id), None)
    if not existing:
        raise GuardrailError("cart_item_not_found", f"Dish '{target_id}' is not in your cart.", status_code=404)

    if quantity <= 0:
        db.delete(existing)
        cart.items.remove(existing)
        if not cart.items:
            cart.restaurant_id = None
    else:
        if quantity > MAX_ITEM_QUANTITY:
            raise GuardrailError("invalid_quantity", f"Maximum quantity per dish is {MAX_ITEM_QUANTITY}.")
        assert_dish_safe_for_user(existing.dish, user)
        existing.quantity = quantity
        existing.unit_price = existing.dish.price

    cart.updated_at = utcnow()
    db.commit()
    return serialize_cart(db, user)


def clear_cart(db: Session, user: User) -> dict:
    cart = _get_or_create_cart(db, user)
    for ci in list(cart.items):
        db.delete(ci)
    cart.items.clear()
    cart.restaurant_id = None
    cart.updated_at = utcnow()
    db.commit()
    return serialize_cart(db, user)


def _load_validated_cart(db: Session, user: User) -> tuple[Cart, Restaurant, int, int, str]:
    """Validate cart non-empty, restaurant open, and all dishes safe for current profile."""
    stmt = (
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.dish), selectinload(Cart.restaurant))
        .where(Cart.user_id == user.id)
    )
    cart = db.scalars(stmt).first()
    if not cart or not cart.items or not cart.restaurant:
        raise GuardrailError("empty_cart", "Your cart is empty. Add at least one dish first.")

    rest = cart.restaurant
    assert_restaurant_open(rest)

    tuples: list[tuple[str, int, int]] = []
    total = 0
    max_prep = 0
    for ci in cart.items:
        assert_dish_safe_for_user(ci.dish, user)
        ci.unit_price = ci.dish.price
        total += ci.quantity * ci.unit_price
        max_prep = max(max_prep, ci.dish.prep_minutes)
        tuples.append((ci.dish_id, ci.quantity, ci.unit_price))

    _, travel_min = compute_travel_minutes(rest, user)
    eta_minutes = max_prep + travel_min
    cart_hash = compute_cart_hash(rest.id, tuples)
    return cart, rest, total, eta_minutes, cart_hash


def preview_order(db: Session, user: User) -> dict:
    """Validate cart and issue a single-use, expiring confirmation_id bound to user + cart hash."""
    cart, rest, total, eta_minutes, cart_hash = _load_validated_cart(db, user)
    now = utcnow()
    expires_at = now + timedelta(seconds=CONFIRMATION_TTL_SECONDS)
    high_value = requires_high_value_reconfirmation(total)

    confirmation_id = f"cnf_{secrets.token_hex(8)}"
    conf = OrderConfirmation(
        id=confirmation_id,
        user_id=user.id,
        restaurant_id=rest.id,
        cart_hash=cart_hash,
        total=total,
        eta_minutes=eta_minutes,
        requires_high_value_confirm=high_value,
        expires_at=expires_at,
    )
    db.add(conf)
    db.commit()

    cart_view = serialize_cart(db, user, cart)
    return {
        "confirmation_id": confirmation_id,
        "expires_at": expires_at.isoformat() + "Z",
        "ttl_seconds": CONFIRMATION_TTL_SECONDS,
        "delivery_address": user.address,
        "high_value_threshold": HIGH_VALUE_THRESHOLD,
        "requires_high_value_confirm": high_value,
        "warning": (
            f"Order total ₹{total} exceeds ₹{HIGH_VALUE_THRESHOLD}. "
            "Explicit re-confirmation is required (confirm_high_value=true) before placing this order."
            if high_value
            else None
        ),
        **cart_view,
    }


def serialize_order(order: Order) -> dict:
    status = derive_order_status(order)
    stages = [name for _, name in ORDER_LIFECYCLE_SECONDS]
    step_index = stages.index(status) if status in stages else -1
    return {
        "id": order.id,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": order.restaurant_name,
        "confirmation_id": order.confirmation_id,
        "total": order.total,
        "eta_minutes": order.eta_minutes,
        "delivery_address": order.delivery_address,
        "status": status,
        "stages": stages,
        "step_index": step_index,
        "cancellable": status in CANCELLABLE_STATUSES,
        "created_at": order.created_at.isoformat() + "Z",
        "cancelled_at": order.cancelled_at.isoformat() + "Z" if order.cancelled_at else None,
        "items": [
            {
                "dish_id": item.dish_id,
                "name": item.name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "line_total": item.line_total,
            }
            for item in sorted(order.items, key=lambda x: x.dish_id)
        ],
    }


def place_order(
    db: Session,
    user: User,
    confirmation_id: str,
    *,
    confirm_high_value: bool = False,
) -> dict:
    """Place an order only with a valid, unexpired, single-use confirmation_id for this user & cart."""
    conf_id = confirmation_id.strip()
    conf = db.get(OrderConfirmation, conf_id)
    if not conf or conf.user_id != user.id:
        raise GuardrailError(
            "invalid_confirmation",
            "Invalid or unknown confirmation_id. Call preview_order first to get a valid confirmation_id.",
            status_code=400,
        )
    if conf.used_at is not None:
        raise GuardrailError(
            "confirmation_used",
            "This confirmation_id has already been used. Call preview_order to generate a new one.",
            status_code=400,
        )
    now = utcnow()
    if conf.expires_at <= now:
        raise GuardrailError(
            "confirmation_expired",
            "This confirmation_id has expired. Call preview_order to generate a fresh one.",
            status_code=400,
        )

    cart, rest, total, eta_minutes, cart_hash = _load_validated_cart(db, user)
    if cart_hash != conf.cart_hash or rest.id != conf.restaurant_id:
        raise GuardrailError(
            "cart_changed",
            "Your cart changed after preview_order. Call preview_order again to confirm the updated cart.",
            status_code=409,
        )

    if requires_high_value_reconfirmation(total) and not confirm_high_value:
        raise GuardrailError(
            "high_value_confirmation_required",
            f"Order total is ₹{total}, which is above ₹{HIGH_VALUE_THRESHOLD}. "
            "Please ask the user to confirm again and pass confirm_high_value=true.",
            status_code=400,
            details={"total": total, "threshold": HIGH_VALUE_THRESHOLD, "confirmation_id": conf.id},
        )

    order = Order(
        id=f"ord_{secrets.token_hex(6)}",
        user_id=user.id,
        restaurant_id=rest.id,
        restaurant_name=rest.name,
        confirmation_id=conf.id,
        total=total,
        eta_minutes=eta_minutes,
        delivery_address=user.address,
        status="PLACED",
        created_at=now,
        updated_at=now,
    )
    db.add(order)
    db.flush()

    for ci in cart.items:
        db.add(
            OrderItem(
                id=str(uuid.uuid4()),
                order_id=order.id,
                dish_id=ci.dish_id,
                name=ci.dish.name,
                quantity=ci.quantity,
                unit_price=ci.unit_price,
                line_total=ci.quantity * ci.unit_price,
            )
        )

    conf.used_at = now
    for ci in list(cart.items):
        db.delete(ci)
    cart.items.clear()
    cart.restaurant_id = None
    cart.updated_at = now
    db.commit()

    db.refresh(order)
    order_loaded = db.scalars(
        select(Order).options(selectinload(Order.items)).where(Order.id == order.id)
    ).first()
    return serialize_order(order_loaded)


def list_orders(db: Session, user: User) -> list[dict]:
    stmt = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.user_id == user.id)
        .order_by(Order.created_at.desc())
    )
    orders = db.scalars(stmt).all()
    changed = False
    for order in orders:
        derived = derive_order_status(order)
        if order.status != derived:
            order.status = derived
            changed = True
    if changed:
        db.commit()
    return [serialize_order(o) for o in orders]


def track_order(db: Session, user: User, order_id: str) -> dict:
    stmt = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id.strip(), Order.user_id == user.id)
    )
    order = db.scalars(stmt).first()
    if not order:
        raise GuardrailError("order_not_found", f"Order '{order_id}' not found.", status_code=404)

    derived = derive_order_status(order)
    if order.status != derived:
        order.status = derived
        order.updated_at = utcnow()
        db.commit()
    return serialize_order(order)


def cancel_order(db: Session, user: User, order_id: str) -> dict:
    stmt = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id.strip(), Order.user_id == user.id)
    )
    order = db.scalars(stmt).first()
    if not order:
        raise GuardrailError("order_not_found", f"Order '{order_id}' not found.", status_code=404)

    current_status = derive_order_status(order)
    if current_status == "CANCELLED":
        raise GuardrailError("already_cancelled", f"Order '{order.id}' is already cancelled.", status_code=400)
    if current_status not in CANCELLABLE_STATUSES:
        raise GuardrailError(
            "cannot_cancel",
            f"Order '{order.id}' is already {current_status} and cannot be cancelled.",
            status_code=400,
        )

    now = utcnow()
    order.status = "CANCELLED"
    order.cancelled_at = now
    order.updated_at = now
    db.commit()
    return serialize_order(order)
