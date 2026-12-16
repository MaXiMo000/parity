"""Engine and session setup. Sync SQLAlchemy: routes are plain `def`s that
FastAPI runs in its threadpool."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker


def sqlalchemy_url(url: str) -> str:
    """Hosts such as Render hand out postgres:// or postgresql:// URLs,
    which SQLAlchemy maps to psycopg2; this app ships psycopg 3."""
    return re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", url)


DATABASE_URL = sqlalchemy_url(os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://parity:parity@127.0.0.1:5441/parity"
))

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

# A fixed UUID so the row never depends on insertion order.
DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000001"


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def ensure_default_user(session: Session) -> None:
    """Idempotent — safe to call on every app startup."""
    from app.models import User

    if session.get(User, DEFAULT_USER_ID) is None:
        session.add(User(id=DEFAULT_USER_ID, github_id=None, username="default"))
        session.commit()
