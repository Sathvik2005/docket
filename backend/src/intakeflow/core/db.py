"""SQLAlchemy engine/session management. One transaction per unit of work."""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from intakeflow.core.config import get_settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str, connect_timeout_s: int = 3) -> Engine:
    if url.startswith("sqlite"):
        from intakeflow.core.sqlite_compat import configure_engine

        engine = create_engine(url, connect_args={"timeout": 30, "check_same_thread": False})
        configure_engine(engine)
        return engine
    return create_engine(
        url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": connect_timeout_s, "options": "-c timezone=UTC"},
    )


@lru_cache
def get_engine() -> Engine:
    s = get_settings()
    return make_engine(s.database_url, s.database_connect_timeout_s)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(get_engine(), expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency. Commits on success, rolls back on any exception."""
    with get_sessionmaker().begin() as session:
        yield session


def ping(engine: Engine) -> None:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
