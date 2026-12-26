"""Bonus: Shareable Group Orders where friends add items safely from a shared link."""

from __future__ import annotations

import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.config import HIGH_VALUE_THRESHOLD, MAX_ITEM_QUANTITY
from backend.database import get_db
from backend.guardrails import (
    GuardrailError,
    assert_restaurant_open,
    check_allergen_violations,
    check_diet_violation,
)
from backend.models import Dish, GroupOrder, GroupOrderItem, Restaurant, User
from backend.schemas import _normalize_allergens, _normalize_diet
from backend.security import get_current_user

router = APIRouter(prefix="/api/groups", tags=["groups"])


class CreateGroupRequest(BaseModel):
    restaurant_id: str = Field(..., min_length=2, max_length=16)
    title: str = Field(default="Team Order", min_length=1, max_length=120)


class AddGroupItemRequest(BaseModel):
    member_name: str = Field(..., min_length=1, max_length=80)
    member_diet: str = Field(default="nonveg")
    member_allergens: list[str] = Field(default_factory=list)
    dish_id: str = Field(..., min_length=2, max_length=16)
    quantity: int = Field(default=1, ge=1, le=MAX_ITEM_QUANTITY)

    _norm_diet = field_validator("member_diet")(_normalize_diet)
    _norm_allergens = field_validator("member_allergens")(_normalize_allergens)


def _serialize_group(group: GroupOrder) -> dict:
    by_member: dict[str, dict] = {}
    total = 0
    item_count = 0
    items_out = []
    for it in sorted(group.items, key=lambda x: x.created_at):
        line_total = it.quantity * it.unit_price
        total += line_total
        item_count += it.quantity
        items_out.append(
            {
                "id": it.id,
                "member_name": it.member_name,
                "member_diet": it.member_diet,
                "member_allergens": list(it.member_allergens or []),
                "dish_id": it.dish_id,
                "name": it.dish.name,
                "veg_type": it.dish.veg_type,
                "quantity": it.quantity,
                "unit_price": it.unit_price,
                "line_total": line_total,
            }
        )
        m = by_member.setdefault(it.member_name, {"member_name": it.member_name, "subtotal": 0, "items": 0})
        m["subtotal"] += line_total
        m["items"] += it.quantity

    rest = group.restaurant
    return {
        "id": group.id,
        "title": group.title,
        "status": group.status,
        "share_path": f"/?group={group.id}",
        "restaurant": {
            "id": rest.id,
            "name": rest.name,
            "city": rest.city,
            "cuisine": rest.cuisine,
            "is_open": rest.is_open,
        },
        "items": items_out,
        "members": list(by_member.values()),
        "item_count": item_count,
        "total": total,
        "requires_high_value_confirm": total > HIGH_VALUE_THRESHOLD,
        "created_at": group.created_at.isoformat() + "Z",
    }


@router.get("")
def list_my_groups(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    stmt = (
        select(GroupOrder)
        .options(selectinload(GroupOrder.restaurant), selectinload(GroupOrder.items).selectinload(GroupOrderItem.dish))
        .where(GroupOrder.host_user_id == user.id)
        .order_by(GroupOrder.created_at.desc())
    )
    groups = db.scalars(stmt).all()
    return {"groups": [_serialize_group(g) for g in groups]}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_group(
    payload: CreateGroupRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    rest = db.get(Restaurant, payload.restaurant_id.strip().upper())
    if not rest:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    assert_restaurant_open(rest)

    group = GroupOrder(
        id=f"grp_{secrets.token_hex(5)}",
        host_user_id=user.id,
        title=payload.title.strip(),
        restaurant_id=rest.id,
        status="OPEN",
    )
    db.add(group)
    db.commit()
    loaded = db.scalars(
        select(GroupOrder)
        .options(selectinload(GroupOrder.restaurant), selectinload(GroupOrder.items).selectinload(GroupOrderItem.dish))
        .where(GroupOrder.id == group.id)
    ).first()
    return _serialize_group(loaded)


@router.get("/{group_id}")
def get_group(group_id: str, db: Session = Depends(get_db)) -> dict:
    """Public share-link endpoint so friends can view a group order and its menu."""
    stmt = (
        select(GroupOrder)
        .options(selectinload(GroupOrder.restaurant), selectinload(GroupOrder.items).selectinload(GroupOrderItem.dish))
        .where(GroupOrder.id == group_id.strip())
    )
    group = db.scalars(stmt).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group order not found")
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id == group.restaurant_id).order_by(Dish.id)).all()
    out = _serialize_group(group)
    out["menu"] = [
        {
            "id": d.id,
            "name": d.name,
            "veg_type": d.veg_type,
            "jain_friendly": d.jain_friendly,
            "spice_level": d.spice_level,
            "allergens": list(d.allergens or []),
            "price": d.price,
        }
        for d in dishes
    ]
    return out


@router.post("/{group_id}/items")
def add_group_item(group_id: str, payload: AddGroupItemRequest, db: Session = Depends(get_db)) -> dict:
    """Friends add an item via shared link — enforced against THEIR own diet & allergens in code."""
    stmt = (
        select(GroupOrder)
        .options(selectinload(GroupOrder.restaurant), selectinload(GroupOrder.items).selectinload(GroupOrderItem.dish))
        .where(GroupOrder.id == group_id.strip())
    )
    group = db.scalars(stmt).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group order not found")
    if group.status != "OPEN":
        raise GuardrailError("group_closed", "This group order is already closed.")

    assert_restaurant_open(group.restaurant)
    dish = db.get(Dish, payload.dish_id.strip().upper())
    if not dish or dish.restaurant_id != group.restaurant_id:
        raise GuardrailError("dish_not_found", "Dish not found on this group order's restaurant menu.", status_code=404)

    allergen_hits = check_allergen_violations(dish, payload.member_allergens)
    if allergen_hits:
        raise GuardrailError(
            "allergen_blocked",
            f"Blocked '{dish.name}' for {payload.member_name}: contains allergen(s) {', '.join(allergen_hits)}.",
        )
    diet_reason = check_diet_violation(dish, payload.member_diet)
    if diet_reason:
        raise GuardrailError("diet_blocked", f"Blocked '{dish.name}' for {payload.member_name}: {diet_reason}.")

    db.add(
        GroupOrderItem(
            id=str(uuid.uuid4()),
            group_id=group.id,
            member_name=payload.member_name.strip(),
            member_diet=payload.member_diet,
            member_allergens=payload.member_allergens,
            dish_id=dish.id,
            quantity=payload.quantity,
            unit_price=dish.price,
        )
    )
    db.commit()
    db.expire_all()
    return get_group(group.id, db)


@router.delete("/{group_id}/items/{item_id}")
def remove_group_item(group_id: str, item_id: str, db: Session = Depends(get_db)) -> dict:
    item = db.scalars(
        select(GroupOrderItem).where(GroupOrderItem.id == item_id, GroupOrderItem.group_id == group_id.strip())
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail="Group item not found")
    db.delete(item)
    db.commit()
    db.expire_all()
    return get_group(group_id, db)
