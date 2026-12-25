"""Password hashing (stdlib scrypt) and opaque DB-backed bearer tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import ApiToken, User, utcnow

_bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    """Hash a password with stdlib scrypt and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt hash in constant time."""
    try:
        scheme, salt_hex, hash_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except ValueError:
        return False
    actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(actual, expected)


def hash_token(raw_token: str) -> str:
    """SHA-256 hash opaque bearer tokens before storing/querying in DB."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_token(db: Session, user: User, label: str = "session") -> str:
    """Create and persist a new opaque bearer token for a user."""
    raw_token = f"tw_{secrets.token_urlsafe(32)}"
    token_row = ApiToken(
        id=str(uuid.uuid4()),
        user_id=user.id,
        token_hash=hash_token(raw_token),
        label=label,
    )
    db.add(token_row)
    db.commit()
    return raw_token


def revoke_token(db: Session, raw_token: str) -> bool:
    """Mark a bearer token as revoked."""
    stmt = select(ApiToken).where(
        ApiToken.token_hash == hash_token(raw_token),
        ApiToken.revoked_at.is_(None),
    )
    token_row = db.scalars(stmt).first()
    if not token_row:
        return False
    token_row.revoked_at = utcnow()
    db.commit()
    return True


def resolve_user_from_token(db: Session, raw_token: str) -> User | None:
    """Look up an active user from a raw bearer token (reused by REST + MCP)."""
    if not raw_token:
        return None
    stmt = (
        select(User)
        .join(ApiToken, ApiToken.user_id == User.id)
        .where(
            ApiToken.token_hash == hash_token(raw_token),
            ApiToken.revoked_at.is_(None),
        )
    )
    return db.scalars(stmt).first()


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency requiring a valid Authorization: Bearer <token> header."""
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization: Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = resolve_user_from_token(db, credentials.credentials)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User | None:
    """Return authenticated user if Bearer token is valid, otherwise None."""
    if not credentials or credentials.scheme.lower() != "bearer":
        return None
    return resolve_user_from_token(db, credentials.credentials)
