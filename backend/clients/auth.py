import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, ForeignKey, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.common import ApiError, COOKIE, internal
from backend.clients.db import Base, database

router = APIRouter()


class Client(Base):
    __tablename__ = "clients"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str]
    role: Mapped[str] = mapped_column(default="client")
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
        )
    ) if token else None
    if account is None:
        raise ApiError(401, "UNAUTHENTICATED", "Войдите в кабинет")
    return account


def require_client(account: Annotated[Client, Depends(require_account)]) -> UUID:
    if account.role != "client":
        raise ApiError(403, "FORBIDDEN", "Нет доступа")
    return account.id


@router.post("/api/v1/auth/login")
def login(data: Login, response: Response, db: Annotated[Session, Depends(database)]):
    client = db.scalar(select(Client).where(Client.username == data.username))
    salt, expected = client.password_hash.split(":") if client else ("0" * 32, "0" * 64)
    if not hmac.compare_digest(password_hash(data.password, salt), expected) or client is None:
        raise ApiError(401, "UNAUTHENTICATED", "Неверный логин или пароль")
    token = secrets.token_urlsafe(32)
    ttl = timedelta(hours=8)
    db.add(LoginSession(token_hash=token_hash(token), client_id=client.id,
                        expires_at=datetime.now(timezone.utc) + ttl))
    db.commit()
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=os.environ.get("COOKIE_SECURE", "true") == "true",
                        max_age=int(ttl.total_seconds()))
    return {"role": client.role}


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
        select(StaffClientAccess.client_id, Client.data_origin)
        .join(Client, Client.id == StaffClientAccess.client_id)
        .where(StaffClientAccess.staff_id == account.id, Client.role == "client")
        .order_by(StaffClientAccess.client_id)
    ).all()
    return {"client_ids": [client_id for client_id, _ in clients],
            "client_origins": {str(client_id): origin for client_id, origin in clients}}
