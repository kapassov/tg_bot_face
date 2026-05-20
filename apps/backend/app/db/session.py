"""SQLAlchemy engine + session factory.

Engine is shared by web workers, Celery workers and the bot polling loop —
each process gets its own pool. ``pool_pre_ping`` ensures dead connections
from idle workers / DB restarts are detected and replaced.
"""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

_is_sqlite = settings.database_url.startswith("sqlite")

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    future=True,
    pool_size=20 if not _is_sqlite else 5,
    max_overflow=10 if not _is_sqlite else 0,
    pool_recycle=1800,            # recycle every 30min
    pool_timeout=30,
    connect_args=({"check_same_thread": False} if _is_sqlite else {}),
)

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
