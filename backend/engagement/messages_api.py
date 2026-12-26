from datetime import datetime
import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth_client import check_session
from backend.common import ApiError
from backend.engagement.clock import ensure_utc, utc_now
from backend.engagement.db import database, upsert_insert
from backend.engagement.models import DeliveryPreference, Message

router = APIRouter(prefix="/api/v1/messages")
DB = Annotated[Session, Depends(database)]
Actor = Annotated[UUID, Depends(check_session)]

_EMAIL_RE = re.compile(r"^[^@\s]+@(?:[^@\s.]+\.)+[^@\s.]{2,}$")


class MessageItem(BaseModel):
    id: UUID
    channel: str
    status: str
    subject: str
    body: str
    action_path: str | None
    reason_code: str
    read_at: datetime | None
    sent_at: datetime | None
    created_at: datetime


class MessageListResponse(BaseModel):
    items: list[MessageItem]
    unread_count: int
    has_history: bool


class PreferenceResponse(BaseModel):
    inbox_enabled: bool
    email_enabled: bool
    email_address: str | None


class PreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inbox_enabled: StrictBool
    email_enabled: StrictBool
    email_address: str | None = None


def _to_message_item(row: Message) -> MessageItem:
    return MessageItem(
        id=row.id,
        channel=row.channel,
        status=row.status,
        subject=row.subject,
        body=row.body,
        action_path=row.action_path,
        reason_code=row.reason_code,
        read_at=ensure_utc(row.read_at) if row.read_at is not None else None,
        sent_at=ensure_utc(row.sent_at) if row.sent_at is not None else None,
        created_at=ensure_utc(row.created_at),
    )


def _normalize_and_validate_email(email_address: str | None, *, email_enabled: bool) -> str | None:
    trimmed = email_address.strip() if email_address is not None else ""
    normalized = trimmed or None
    if email_enabled and normalized is None:
        raise ApiError(
            422,
            "INVALID_INPUT",
            "Укажите email для уведомлений",
            [{"field": "email_address", "code": "INVALID_EMAIL"}],
        )
    if normalized is not None and (len(normalized) > 254 or not _EMAIL_RE.fullmatch(normalized)):
        raise ApiError(
            422,
            "INVALID_INPUT",
            "Укажите корректный email для уведомлений",
            [{"field": "email_address", "code": "INVALID_EMAIL"}],
        )
    return normalized


@router.get("")
def list_messages(db: DB, actor: Actor) -> MessageListResponse:
    rows = db.scalars(
        select(Message)
        .where(
            Message.client_id == actor,
            Message.channel == "inbox",
            Message.status == "sent",
        )
        .order_by(Message.sent_at.desc().nulls_last(), Message.created_at.desc(), Message.id.desc())
    ).all()
    items = [_to_message_item(row) for row in rows]
    unread_count = sum(1 for item in items if item.read_at is None)
    return MessageListResponse(items=items, unread_count=unread_count, has_history=len(items) > 0)


@router.get("/preferences")
def get_preferences(db: DB, actor: Actor) -> PreferenceResponse:
    pref = db.get(DeliveryPreference, actor)
    if pref is None:
        return PreferenceResponse(inbox_enabled=True, email_enabled=False, email_address=None)
    return PreferenceResponse(
        inbox_enabled=pref.inbox_enabled,
        email_enabled=pref.email_enabled,
        email_address=pref.email_address,
    )


@router.put("/preferences")
def update_preferences(payload: PreferenceUpdate, db: DB, actor: Actor) -> PreferenceResponse:
    normalized_email = _normalize_and_validate_email(payload.email_address, email_enabled=payload.email_enabled)
    now_utc = utc_now()
    stmt = upsert_insert(db, DeliveryPreference).values(
        client_id=actor,
        inbox_enabled=payload.inbox_enabled,
        email_enabled=payload.email_enabled,
        email_address=normalized_email,
        updated_at=now_utc,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[DeliveryPreference.client_id],
        set_={
            "inbox_enabled": stmt.excluded.inbox_enabled,
            "email_enabled": stmt.excluded.email_enabled,
            "email_address": stmt.excluded.email_address,
            "updated_at": stmt.excluded.updated_at,
        },
    )
    db.execute(stmt)
    db.commit()
    return PreferenceResponse(
        inbox_enabled=payload.inbox_enabled,
        email_enabled=payload.email_enabled,
        email_address=normalized_email,
    )


@router.post("/{message_id}/read")
def mark_message_read(message_id: UUID, db: DB, actor: Actor) -> MessageItem:
    msg = db.scalar(
        select(Message)
        .where(
            Message.id == message_id,
            Message.client_id == actor,
            Message.channel == "inbox",
            Message.status == "sent",
        )
        .with_for_update()
    )
    if msg is None:
        raise ApiError(404, "NOT_FOUND", "Сообщение не найдено")
    if msg.read_at is None:
        msg.read_at = utc_now()
        db.commit()
    return _to_message_item(msg)
