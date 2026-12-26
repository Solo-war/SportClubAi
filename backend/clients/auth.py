import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, delete, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.common import ApiError, COOKIE, internal
from backend.clients.db import Base, database

router = APIRouter()


class Client(Base):
    __tablename__ = "clients"
    __table_args__ = (CheckConstraint("role IN ('client', 'staff', 'admin')", name="ck_clients_role"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str]
    role: Mapped[str] = mapped_column(default="client")
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    data_origin: Mapped[str | None] = mapped_column(String(32), nullable=True)


class LoginSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StaffClientAccess(Base):
    __tablename__ = "staff_client_access"
    staff_id: Mapped[UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    client_id: Mapped[UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)


class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=256)


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def require_account(request: Request, db: Annotated[Session, Depends(database)]) -> Client:
    token = request.cookies.get(COOKIE)
    account = db.scalar(
        select(Client).join(LoginSession).where(
            LoginSession.token_hash == token_hash(token),
            LoginSession.expires_at > datetime.now(timezone.utc),
            Client.disabled_at.is_(None),
        )
    ) if token else None
    if account is None:
        raise ApiError(401, "UNAUTHENTICATED", "Войдите в кабинет")
    return account


def require_client(account: Annotated[Client, Depends(require_account)]) -> UUID:
    if account.role != "client":
        raise ApiError(403, "FORBIDDEN", "Нет доступа")
    return account.id


def require_admin(account: Annotated[Client, Depends(require_account)]) -> UUID:
    if account.role != "admin":
        raise ApiError(403, "FORBIDDEN", "Нет доступа")
    return account.id


@router.post("/api/v1/auth/login")
def login(data: Login, response: Response, db: Annotated[Session, Depends(database)]):
    client = db.scalar(select(Client).where(Client.username == data.username).with_for_update())
    salt, expected = client.password_hash.split(":") if client else ("0" * 32, "0" * 64)
    if (not hmac.compare_digest(password_hash(data.password, salt), expected)
            or client is None or client.disabled_at is not None):
        raise ApiError(401, "UNAUTHENTICATED", "Неверный логин или пароль")
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    ttl = timedelta(hours=8)
    db.execute(delete(LoginSession).where(LoginSession.client_id == client.id, LoginSession.expires_at <= now))
    db.add(LoginSession(token_hash=token_hash(token), client_id=client.id,
                        expires_at=now + ttl))
    db.commit()
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=os.environ.get("COOKIE_SECURE", "true") == "true",
                        max_age=int(ttl.total_seconds()))
    return {"role": client.role}


@router.post("/api/v1/auth/logout")
def logout(request: Request, response: Response, db: Annotated[Session, Depends(database)]):
    token = request.cookies.get(COOKIE)
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == token_hash(token)))
        db.commit()
    response.delete_cookie(COOKIE, httponly=True, samesite="lax",
                           secure=os.environ.get("COOKIE_SECURE", "true") == "true")
    return {"ok": True}


@router.get("/api/v1/auth/session")
def session_info(account: Annotated[Client, Depends(require_account)]):
    return {"role": account.role}


@router.get("/internal/v1/auth/session", dependencies=[Depends(internal)])
def internal_session(account: Annotated[Client, Depends(require_account)]):
    return {"client_id": account.id, "role": account.role}


@router.get("/internal/v1/auth/staff/clients", dependencies=[Depends(internal)])
def internal_staff_clients(
    account: Annotated[Client, Depends(require_account)],
    db: Annotated[Session, Depends(database)],
):
    if account.role != "staff":
        raise ApiError(403, "FORBIDDEN", "Нет доступа")
    clients = db.execute(
        select(StaffClientAccess.client_id, Client.data_origin, Client.username)
        .join(Client, Client.id == StaffClientAccess.client_id)
        .where(StaffClientAccess.staff_id == account.id, Client.role == "client", Client.disabled_at.is_(None))
        .order_by(StaffClientAccess.client_id)
    ).all()
    return {"client_ids": [client_id for client_id, _, _ in clients],
            "client_origins": {str(client_id): origin for client_id, origin, _ in clients},
            "client_labels": {str(client_id): username for client_id, _, username in clients}}


class CampaignActor(BaseModel):
    actor_id: UUID
    scope: Literal["assigned", "club"]


class CampaignScopes(BaseModel):
    actors: list[CampaignActor] = Field(max_length=100)


@router.post("/internal/v1/auth/campaign-scopes", dependencies=[Depends(internal)])
def campaign_scopes(data: CampaignScopes, db: Annotated[Session, Depends(database)]):
    roles = dict(db.execute(select(Client.id, Client.role).where(
        Client.id.in_([actor.actor_id for actor in data.actors]), Client.disabled_at.is_(None),
    )).all())
    staff_ids = {actor.actor_id for actor in data.actors
                 if actor.scope == "assigned" and roles.get(actor.actor_id) == "staff"}
    active_clients = select(Client.id).where(Client.role == "client", Client.disabled_at.is_(None))
    assigned = {actor_id: [] for actor_id in staff_ids}
    if staff_ids:
        for staff_id, client_id in db.execute(select(StaffClientAccess.staff_id, StaffClientAccess.client_id)
                .where(StaffClientAccess.staff_id.in_(staff_ids), StaffClientAccess.client_id.in_(active_clients))
                .order_by(StaffClientAccess.client_id)):
            assigned[staff_id].append(client_id)
    club_allowed = any(actor.scope == "club" and roles.get(actor.actor_id) == "admin" for actor in data.actors)
    club_clients = list(db.scalars(active_clients.order_by(Client.id))) if club_allowed else []
    items = []
    for actor in data.actors:
        authorized = (roles.get(actor.actor_id) == ("admin" if actor.scope == "club" else "staff"))
        client_ids = (club_clients if actor.scope == "club" else assigned.get(actor.actor_id, [])) if authorized else []
        items.append({"actor_id": actor.actor_id, "scope": actor.scope,
                      "authorized": authorized, "client_ids": client_ids})
    return {"items": items}
