"""Database connection for mock Epic."""

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import Engine
from sqlmodel import Session, create_engine

DB_PATH = Path(__file__).resolve().parent / "db.sqlite"

engine: Engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session


def begin_write(session: Session) -> None:
    """Take SQLite's write lock now, so nothing can change between our checks and our changes."""
    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
