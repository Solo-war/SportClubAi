from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.dialects.postgresql.dml import Insert as PostgresInsert
from sqlalchemy.dialects.sqlite.dml import Insert as SQLiteInsert
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from backend.auth_client import (
    StaffIdentity,
    check_session,
    check_staff_session,
    clients_call,
    require_staff_client,
    staff_client_ids,
)
from backend.engagement import db as engagement_db
from backend.engagement.main import app as engagement_app
from backend.training import clients as training_clients


class _DummyBase(DeclarativeBase):
    pass


class _DummyRow(_DummyBase):
    __tablename__ = "_infra_dummy_rows"
    id: Mapped[int] = mapped_column(primary_key=True)


def test_training_reuses_shared_auth_client():
    assert training_clients.StaffIdentity is StaffIdentity
    assert training_clients.clients_call is clients_call
    assert training_clients.check_session is check_session
    assert training_clients.check_staff_session is check_staff_session
    assert training_clients.staff_client_ids is staff_client_ids
    assert training_clients.require_staff_client is require_staff_client
    assert training_clients.httpx is httpx


def test_engagement_health_ready(monkeypatch):
    monkeypatch.setattr("backend.engagement.main.check_db_ready", lambda: True)
    client = TestClient(engagement_app)
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_engagement_health_not_ready(monkeypatch):
    monkeypatch.setattr("backend.engagement.main.check_db_ready", lambda: False)
    client = TestClient(engagement_app)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "reason": "DATABASE_UNAVAILABLE"}


def test_engagement_db_url_override_and_default(monkeypatch):
    monkeypatch.setenv("ENGAGEMENT_DATABASE_URL", "sqlite://")
    assert engagement_db.database_url() == "sqlite://"

    monkeypatch.delenv("ENGAGEMENT_DATABASE_URL", raising=False)
    monkeypatch.setenv("ENGAGEMENT_DB_PASSWORD", "secret")
    monkeypatch.delenv("ENGAGEMENT_DB_HOST", raising=False)
    assert engagement_db.database_url() == "postgresql+psycopg://engagement:secret@db/engagement_db"

    monkeypatch.setenv("ENGAGEMENT_DB_HOST", "postgres.internal")
    assert engagement_db.database_url() == "postgresql+psycopg://engagement:secret@postgres.internal/engagement_db"


def test_engagement_db_session_readiness_and_upsert(monkeypatch):
    assert issubclass(engagement_db.Base, DeclarativeBase)
    engagement_db.engine.cache_clear()
    try:
        monkeypatch.delenv("ENGAGEMENT_DATABASE_URL", raising=False)
        monkeypatch.delenv("ENGAGEMENT_DB_PASSWORD", raising=False)
        assert engagement_db.check_db_ready() is False

        engagement_db.engine.cache_clear()
        monkeypatch.setenv("ENGAGEMENT_DATABASE_URL", "sqlite://")
        assert engagement_db.check_db_ready() is True

        factory = engagement_db.session_factory()
        with factory() as session:
            assert session.execute(text("SELECT 1")).scalar_one() == 1
            assert isinstance(engagement_db.upsert_insert(session, _DummyRow), SQLiteInsert)

        with engagement_db.Session() as session:
            assert session.execute(text("SELECT 1")).scalar_one() == 1

        gen = engagement_db.database()
        db = next(gen)
        try:
            assert db.execute(text("SELECT 1")).scalar_one() == 1
        finally:
            gen.close()

        pg_bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
        assert isinstance(engagement_db.upsert_insert(pg_bind, _DummyRow), PostgresInsert)
    finally:
        if engagement_db.engine.cache_info().currsize:
            engagement_db.engine().dispose()
        engagement_db.engine.cache_clear()
