import os
from functools import lru_cache

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import Session as OrmSession


@lru_cache(maxsize=1)
def engine():
    return create_engine(URL.create(
        "postgresql+psycopg", username="training", password=os.environ["TRAINING_DB_PASSWORD"],
        host=os.environ.get("TRAINING_DB_HOST", "db"), database="training_db",
    ), pool_pre_ping=True)


def Session():
    return OrmSession(engine(), expire_on_commit=False)


def database():
    with Session() as session:
        yield session
