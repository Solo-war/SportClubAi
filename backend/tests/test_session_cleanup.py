from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import Response
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.engagement.models import Base as EngagementBase, Campaign


def test_login_prunes_expired_sessions_for_account(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    from backend.clients.auth import Base as ClientsBase, Client, Login, LoginSession, login, password_hash

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    ClientsBase.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    salt = "a" * 32
    with factory.begin() as db:
        user = Client(username="cleanup-user", role="client", password_hash=f"{salt}:{password_hash('secret123', salt)}")
        db.add(user)
        db.flush()
        db.add(LoginSession(token_hash="expired-1", client_id=user.id, expires_at=now - timedelta(hours=1)))
        db.add(LoginSession(token_hash="active-1", client_id=user.id, expires_at=now + timedelta(hours=4)))
        user_id = user.id

    with factory() as db:
        result = login(Login(username="cleanup-user", password="secret123"), Response(), db)
        assert result == {"role": "client"}
        hashes = set(db.scalars(select(LoginSession.token_hash).where(LoginSession.client_id == user_id)).all())
        assert "expired-1" not in hashes
        assert "active-1" in hashes
        assert len(hashes) == 2


def test_default_campaign_satisfies_scope_owner_check_constraint():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    EngagementBase.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as db:
        campaign = Campaign(
            id=uuid4(),
            name="Default legacy campaign",
            channels=["inbox"],
            subject_template="Subject",
            body_template="Body",
        )
        db.add(campaign)
        db.flush()
        assert campaign.scope == "legacy"
        assert campaign.status == "paused"
