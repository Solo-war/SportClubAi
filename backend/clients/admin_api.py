import os
import secrets
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.clients.auth import Client, LoginSession, StaffClientAccess, password_hash, require_admin
from backend.clients.db import Session as SessionFactory, database
from backend.common import ApiError

router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin)])
Database = Annotated[Session, Depends(database)]


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=100, pattern=r"^\S+$")
    password: str = Field(min_length=1, max_length=256)
    role: Literal["client", "staff"]


class AccountPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disabled: bool | None = None
    password: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def validate_changes(self):
        if self.disabled is None and self.password is None:
            raise ValueError("An account change is required")
        return self


def encoded_password(password: str) -> str:
    salt = secrets.token_hex(16)
    return f"{salt}:{password_hash(password, salt)}"


def account_data(account: Client, client_ids=()):
    return {"id": account.id, "username": account.username, "role": account.role,
            "disabled_at": account.disabled_at, "client_ids": list(client_ids)}


@router.get("/accounts")
def list_accounts(db: Database):
    assignments = {}
    for staff_id, client_id in db.execute(select(StaffClientAccess.staff_id, StaffClientAccess.client_id)
            .order_by(StaffClientAccess.client_id)):
        assignments.setdefault(staff_id, []).append(client_id)
    return {"items": [account_data(row, assignments.get(row.id, []))
                      for row in db.scalars(select(Client).order_by(Client.username))]}


@router.post("/accounts", status_code=201)
def create_account(data: AccountCreate, db: Database):
    account = Client(username=data.username, password_hash=encoded_password(data.password), role=data.role)
    db.add(account)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "ACCOUNT_EXISTS", "Логин уже занят")
    return account_data(account)


@router.patch("/accounts/{account_id}")
def patch_account(account_id: UUID, data: AccountPatch, db: Database):
    account = db.scalar(select(Client).where(Client.id == account_id).with_for_update())
    if account is None:
        raise ApiError(404, "NOT_FOUND", "Учётная запись не найдена")
    if account.role == "admin":
        raise ApiError(403, "FORBIDDEN", "Нет доступа")
    if data.disabled is not None:
        account.disabled_at = (account.disabled_at or datetime.now(timezone.utc)) if data.disabled else None
    if data.password is not None:
        account.password_hash = encoded_password(data.password)
    if data.disabled or data.password is not None:
        db.execute(delete(LoginSession).where(LoginSession.client_id == account.id))
    db.commit()
    ids = db.scalars(select(StaffClientAccess.client_id).where(StaffClientAccess.staff_id == account.id))
    return account_data(account, ids)


@router.put("/staff/{staff_id}/clients/{client_id}")
def assign_client(staff_id: UUID, client_id: UUID, db: Database):
    staff = db.scalar(select(Client).where(Client.id == staff_id).with_for_update())
    client = db.get(Client, client_id)
    if staff is None or staff.role != "staff" or client is None or client.role != "client":
        raise ApiError(404, "NOT_FOUND", "Учётная запись не найдена")
    if db.get(StaffClientAccess, (staff_id, client_id)) is None:
        db.add(StaffClientAccess(staff_id=staff_id, client_id=client_id))
    db.commit()
    return {"ok": True}


@router.delete("/staff/{staff_id}/clients/{client_id}")
def revoke_client(staff_id: UUID, client_id: UUID, db: Database):
    db.scalar(select(Client.id).where(Client.id == staff_id).with_for_update())
    db.execute(delete(StaffClientAccess).where(StaffClientAccess.staff_id == staff_id,
                                               StaffClientAccess.client_id == client_id))
    db.commit()
    return {"ok": True}


def main():
    username, password = os.environ.get("ADMIN_USERNAME", "admin"), os.environ.get("ADMIN_PASSWORD", "")
    if not username or len(username) > 100 or any(c.isspace() for c in username) or not 1 <= len(password) <= 256:
        raise SystemExit("Valid ADMIN_USERNAME and ADMIN_PASSWORD are required")
    with SessionFactory.begin() as db:
        existing = db.scalar(select(Client).where(Client.username == username))
        if existing is not None:
            if existing.role != "admin":
                raise SystemExit("Account already exists with a different role")
            return
        db.add(Client(username=username, password_hash=encoded_password(password), role="admin"))


if __name__ == "__main__":
    main()
