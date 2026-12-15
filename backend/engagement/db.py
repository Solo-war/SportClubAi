from collections.abc import Iterator
from functools import lru_cache
import os

from sqlalchemy import URL, create_engine, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session as OrmSession, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def database_url() -> str:
    override = os.environ.get("ENGAGEMENT_DATABASE_URL")
    if override:
        return override
    return URL.create(
        "postgresql+psycopg",
        username="engagement",
        password=os.environ["ENGAGEMENT_DB_PASSWORD"],
        host=os.environ.get("ENGAGEMENT_DB_HOST", "db"),
        database="engagement_db",
    ).render_as_string(hide_password=False)


@lru_cache(maxsize=1)
def engine():
    url = database_url()
    if url.startswith("sqlite"):
        kwargs: dict = {"connect_args": {"check_same_thread": False}, "pool_pre_ping": True}
        if url in {"sqlite://", "sqlite:///:memory:"}:
            kwargs["poolclass"] = StaticPool
        return create_engine(url, **kwargs)
    return create_engine(url, pool_pre_ping=True)


def session_factory() -> sessionmaker[OrmSession]:
    return sessionmaker(engine(), expire_on_commit=False)


def Session() -> OrmSession:
    return session_factory()()


def database() -> Iterator[OrmSession]:
    with Session() as session:
        yield session


def upsert_insert(db, model):
    bind = db.get_bind() if hasattr(db, "get_bind") else db
    dialect = bind.dialect.name
    if dialect == "postgresql":
        return pg_insert(model)
    if dialect == "sqlite":
        return sqlite_insert(model)
    raise ValueError(f"Unsupported dialect for upsert_insert: {dialect}")


def check_db_ready() -> bool:
    try:
        with engine().connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except (SQLAlchemyError, KeyError):
        return False
