"""Database engine and session helper."""

from collections.abc import Iterator

from sqlalchemy.pool import NullPool
from sqlmodel import Session, SQLModel, create_engine

from . import config

_engine_kwargs: dict = {"pool_pre_ping": True}
if config.DATABASE_URL.startswith("sqlite"):
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
elif config.ON_VERCEL:
    # Serverless functions should not hold connections open between requests.
    _engine_kwargs["poolclass"] = NullPool

engine = create_engine(config.DATABASE_URL, **_engine_kwargs)

_initialized = False


def init_db() -> None:
    """Create tables if they don't exist. Safe to call many times."""
    global _initialized
    if _initialized:
        return
    from . import models  # noqa: F401  (registers tables)

    SQLModel.metadata.create_all(engine)
    _initialized = True


def get_session() -> Iterator[Session]:
    init_db()
    with Session(engine) as session:
        yield session
