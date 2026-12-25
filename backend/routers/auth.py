"""Authentication, profile, and automated-eval token routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.commerce import serialize_user
from backend.config import CITY_DEFAULT_COORDS
from backend.database import get_db
from backend.models import User
from backend.schemas import (
    EvalTokenRequest,
    LoginRequest,
    ProfileUpdateRequest,
    SignupRequest,
)
from backend.security import (
    get_current_user,
    hash_password,
    issue_token,
    revoke_token,
    verify_password,
)

router = APIRouter(tags=["auth"])
_bearer_scheme = HTTPBearer(auto_error=False)


def _coords_for_city(city: str, lat: float | None = None, lng: float | None = None) -> tuple[float, float]:
    if lat is not None and lng is not None:
        return lat, lng
    return CITY_DEFAULT_COORDS.get(city, CITY_DEFAULT_COORDS["Bengaluru"])


@router.post("/api/auth/signup", status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, db: Session = Depends(get_db)) -> dict:
    existing = db.scalars(select(User).where(User.email == payload.email)).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    lat, lng = _coords_for_city(payload.city)
    user = User(
        id=str(uuid.uuid4()),
        email=payload.email,
        password_hash=hash_password(payload.password),
        name=payload.name.strip(),
        address=payload.address.strip(),
        city=payload.city,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget=payload.default_budget,
        is_eval_user=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = issue_token(db, user, label="web_signup")
    return {"token": token, "user": serialize_user(user)}


@router.post("/api/auth/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> dict:
    user = db.scalars(select(User).where(User.email == payload.email)).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    token = issue_token(db, user, label="web_login")
    return {"token": token, "user": serialize_user(user)}


@router.post("/api/auth/logout")
def logout(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> dict:
    if credentials and credentials.scheme.lower() == "bearer":
        revoke_token(db, credentials.credentials)
    return {"ok": True}


@router.get("/api/profile")
def get_profile(user: User = Depends(get_current_user)) -> dict:
    return {"user": serialize_user(user)}


@router.put("/api/profile")
def update_profile(
    payload: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if payload.name is not None:
        user.name = payload.name.strip()
    if payload.address is not None:
        user.address = payload.address.strip()
    if payload.city is not None:
        city_changed = payload.city != user.city
        user.city = payload.city
        if city_changed and payload.lat is None and payload.lng is None:
            user.lat, user.lng = _coords_for_city(payload.city)
    if payload.lat is not None:
        user.lat = payload.lat
    if payload.lng is not None:
        user.lng = payload.lng
    if payload.diet is not None:
        user.diet = payload.diet
    if payload.allergens is not None:
        user.allergens = payload.allergens
    if payload.default_budget is not None:
        user.default_budget = payload.default_budget

    db.commit()
    db.refresh(user)
    return {"user": serialize_user(user)}


@router.post("/api/eval/token")
def create_eval_token(payload: EvalTokenRequest, db: Session = Depends(get_db)) -> dict:
    """Required contract endpoint: creates a fresh user with the given profile and returns a bearer token."""
    user_id = str(uuid.uuid4())
    lat, lng = _coords_for_city(payload.city, payload.lat, payload.lng)
    user = User(
        id=user_id,
        email=f"eval-{user_id}@twiggy.local",
        password_hash=hash_password(uuid.uuid4().hex),
        name="Eval User",
        address=payload.address.strip() if payload.address else f"{payload.city} Center",
        city=payload.city,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget=payload.budget,
        is_eval_user=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = issue_token(db, user, label="eval_token")
    return {"token": token}
