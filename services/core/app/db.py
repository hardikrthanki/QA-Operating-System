from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import DATABASE_URL


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str = DATABASE_URL) -> Engine:
    if database_url.startswith("sqlite:///"):
        database_path = database_url.removeprefix("sqlite:///")
        Path(database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        sqlite_engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False, "timeout": 15},
            future=True,
        )
        @event.listens_for(sqlite_engine, "connect")
        def _enable_foreign_keys(connection, _record) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
        return sqlite_engine
    return create_engine(database_url, future=True, pool_pre_ping=True)


engine = make_engine()
SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionFactory()
    try:
        yield db
    finally:
        db.close()

