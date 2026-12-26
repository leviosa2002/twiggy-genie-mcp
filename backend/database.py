"""SQLAlchemy engine and session management (SQLite local, Postgres/Neon prod)."""

from __future__ import annotations

import importlib.util
import ssl
from collections.abc import Generator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import DATABASE_URL


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _normalize_database_url(raw_url: str) -> tuple[str, dict, str]:
    """Normalize SQLite / Neon Postgres URLs (prefer psycopg v3 on Render, fallback to pg8000)."""
    cleaned_raw = raw_url.strip().strip('"').strip("'")
    if cleaned_raw.startswith("sqlite"):
        return cleaned_raw, {"check_same_thread": False}, "sqlite"

    parts = urlsplit(cleaned_raw)
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)

    if _has_module("psycopg"):
        # psycopg v3 natively supports Neon sslmode/channel_binding; prepare_threshold=None works with -pooler.
        scheme = "postgresql+psycopg"
        has_sslmode = any(k.lower() == "sslmode" for k, _ in query_pairs)
        if not has_sslmode and "neon.tech" in (parts.hostname or ""):
            query_pairs.append(("sslmode", "require"))
        clean_url = urlunsplit((scheme, parts.netloc, parts.path, urlencode(query_pairs), parts.fragment))
        connect_args: dict = {"connect_timeout": 15, "prepare_threshold": None}
        label = f"psycopg -> {parts.hostname}:{parts.port or 5432}{parts.path}"
        return clean_url, connect_args, label

    # Fallback: pure-Python pg8000 driver (strip params pg8000 doesn't parse).
    scheme = "postgresql+pg8000"
    use_ssl = any(k.lower() == "sslmode" and v.lower() != "disable" for k, v in query_pairs)
    filtered = [(k, v) for k, v in query_pairs if k.lower() not in ("sslmode", "channel_binding")]
    clean_url = urlunsplit((scheme, parts.netloc, parts.path, urlencode(filtered), parts.fragment))
    connect_args = {"timeout": 15}
    if use_ssl or "neon.tech" in (parts.hostname or ""):
        connect_args["ssl_context"] = ssl.create_default_context()
    label = f"pg8000 -> {parts.hostname}:{parts.port or 5432}{parts.path}"
    return clean_url, connect_args, label


SQLALCHEMY_URL, CONNECT_ARGS, DB_TARGET_LABEL = _normalize_database_url(DATABASE_URL)

engine_kwargs: dict = {
    "connect_args": CONNECT_ARGS,
    "pool_pre_ping": True,
}
if not SQLALCHEMY_URL.startswith("sqlite"):
    engine_kwargs["pool_recycle"] = 240

engine = create_engine(SQLALCHEMY_URL, **engine_kwargs)

if SQLALCHEMY_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
