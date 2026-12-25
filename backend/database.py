"""SQLAlchemy engine and session management (SQLite local, Postgres/Neon prod)."""

from __future__ import annotations

import ssl
from collections.abc import Generator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import DATABASE_URL


def _normalize_database_url(raw_url: str) -> tuple[str, dict]:
    """Convert Neon/Render Postgres URLs to pure-Python pg8000 driver cleanly."""
    if raw_url.startswith("sqlite"):
        return raw_url, {"check_same_thread": False}

    # Normalize scheme to postgresql+pg8000://
    parts = urlsplit(raw_url)
    scheme = parts.scheme
    if scheme in ("postgres", "postgresql", "postgresql+psycopg", "postgresql+psycopg2"):
        scheme = "postgresql+pg8000"

    # Strip query params pg8000 does not understand (e.g. sslmode, channel_binding)
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    use_ssl = any(k.lower() == "sslmode" and v.lower() != "disable" for k, v in query_pairs)
    filtered = [(k, v) for k, v in query_pairs if k.lower() not in ("sslmode", "channel_binding")]
    clean_url = urlunsplit((scheme, parts.netloc, parts.path, urlencode(filtered), parts.fragment))

    connect_args: dict = {}
    if use_ssl or "neon.tech" in parts.netloc:
        connect_args["ssl_context"] = ssl.create_default_context()
    return clean_url, connect_args


SQLALCHEMY_URL, CONNECT_ARGS = _normalize_database_url(DATABASE_URL)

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
