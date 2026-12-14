from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
from sqlalchemy import case, select, update
from sqlalchemy.orm import Session

from backend.auth_client import StaffIdentity, check_staff_session, staff_client_ids
from backend.common import ApiError
from backend.engagement.campaigns import AudienceCandidate, preview_campaign_audience
from backend.engagement.clock import ensure_utc, utc_now
from backend.engagement.db import database
from backend.engagement.models import ActivitySummary, Campaign, DeliveryAttempt, Message

router = APIRouter(prefix="/api/v1/staff/engagement")
DB = Annotated[Session, Depends(database)]
Staff = Annotated[StaffIdentity, Depends(check_staff_session)]

Channel = Literal["inbox", "email"]
CampaignStatus = Literal["active", "paused"]
MessageStatus = Literal["queued", "sent", "cancelled", "failed", "uncertain"]


def _normalize_required_text(value: str, *, max_length: int | None, label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Заполните поле «{label}»")
    if max_length is not None and len(cleaned) > max_length:
        raise ValueError(f"Поле «{label}» не должно превышать {max_length} символов")
    return cleaned


def _normalize_action_path(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 120:
        raise ValueError("Путь действия не должен превышать 120 символов")
    return cleaned


def _normalize_channels(value: list[Channel]) -> list[Channel]:
    deduped = list(dict.fromkeys(value))
    if not deduped:
        raise ValueError("Выберите хотя бы один канал доставки")
    return deduped


class CampaignItem(BaseModel):
    id: UUID
    name: str
    status: CampaignStatus
    absence_days_threshold: int
    channels: list[Channel]
    subject_template: str
    body_template: str
    action_path: str | None
    created_at: datetime
    updated_at: datetime


class CampaignListResponse(BaseModel):
    items: list[CampaignItem]


class CampaignCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    status: CampaignStatus = "active"
    absence_days_threshold: StrictInt = Field(default=14, ge=1)
    channels: list[Channel]
    subject_template: str
    body_template: str
    action_path: str | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _normalize_required_text(value, max_length=160, label="Название кампании")

    @field_validator("subject_template")
    @classmethod
    def _validate_subject(cls, value: str) -> str:
        return _normalize_required_text(value, max_length=200, label="Заголовок сообщения")

    @field_validator("body_template")
    @classmethod
    def _validate_body(cls, value: str) -> str:
        return _normalize_required_text(value, max_length=None, label="Текст сообщения")

    @field_validator("action_path")
    @classmethod
    def _validate_action_path(cls, value: str | None) -> str | None:
        return _normalize_action_path(value)

    @field_validator("channels")
    @classmethod
    def _validate_channels(cls, value: list[Channel]) -> list[Channel]:
        return _normalize_channels(value)


class CampaignUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    status: CampaignStatus | None = None
    absence_days_threshold: StrictInt | None = Field(default=None, ge=1)
    channels: list[Channel] | None = None
    subject_template: str | None = None
    body_template: str | None = None
    action_path: str | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_required_text(value, max_length=160, label="Название кампании")

    @field_validator("subject_template")
    @classmethod
    def _validate_subject(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_required_text(value, max_length=200, label="Заголовок сообщения")

    @field_validator("body_template")
    @classmethod
    def _validate_body(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_required_text(value, max_length=None, label="Текст сообщения")

    @field_validator("action_path")
    @classmethod
    def _validate_action_path(cls, value: str | None) -> str | None:
        return _normalize_action_path(value)

    @field_validator("channels")
    @classmethod
    def _validate_channels(cls, value: list[Channel] | None) -> list[Channel] | None:
        if value is None:
            return None
        return _normalize_channels(value)

    @model_validator(mode="after")
    def _reject_null_required_fields(self) -> "CampaignUpdate":
        non_nullable = (
            "name",
            "status",
            "absence_days_threshold",
            "channels",
            "subject_template",
            "body_template",
        )
        for field_name in non_nullable:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"Поле «{field_name}» не может быть пустым")
        return self


class AudienceResponse(BaseModel):
    items: list[AudienceCandidate]


class DeliveryAttemptItem(BaseModel):
    id: UUID
    channel: str
    status: str
    error_message: str | None
    attempted_at: datetime


class DeliveryItem(BaseModel):
    id: UUID
    client_id: UUID
    campaign_id: UUID | None
    campaign_name: str | None
    system_kind: str | None
    channel: str
    status: str
    subject: str
    reason_code: str
    cancel_reason: str | None
    sent_at: datetime | None
    created_at: datetime
    attempts: list[DeliveryAttemptItem]


class DeliveryListResponse(BaseModel):
    items: list[DeliveryItem]
    has_more: bool


def _to_campaign_item(campaign: Campaign) -> CampaignItem:
    return CampaignItem(
        id=campaign.id,
        name=campaign.name,
        status=campaign.status,
        absence_days_threshold=campaign.absence_days_threshold,
        channels=list(campaign.channels),
        subject_template=campaign.subject_template,
        body_template=campaign.body_template,
        action_path=campaign.action_path,
        created_at=ensure_utc(campaign.created_at),
        updated_at=ensure_utc(campaign.updated_at),
    )


def _pull_next_check_forward(db: Session, now_utc: datetime) -> None:
    """Pull future next_check_at schedules back to now_utc so Beat picks up newly eligible clients."""
    db.execute(
        update(ActivitySummary)
        .where(ActivitySummary.next_check_at > now_utc)
        .values(
            next_check_at=case(
                (ActivitySummary.next_check_at > now_utc, now_utc),
                else_=ActivitySummary.next_check_at,
            )
        )
    )


def _require_campaign(db: Session, campaign_id: UUID) -> Campaign:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ApiError(404, "NOT_FOUND", "Кампания не найдена")
    return campaign


@router.get("/campaigns")
def list_campaigns(db: DB, staff: Staff) -> CampaignListResponse:
    rows = db.scalars(
        select(Campaign).order_by(Campaign.created_at.desc(), Campaign.id.desc())
    ).all()
    return CampaignListResponse(items=[_to_campaign_item(row) for row in rows])


@router.post("/campaigns", status_code=201)
def create_campaign(payload: CampaignCreate, db: DB, staff: Staff) -> CampaignItem:
    now_utc = utc_now()
    campaign = Campaign(
        id=uuid4(),
        name=payload.name,
        status=payload.status,
        absence_days_threshold=payload.absence_days_threshold,
        channels=list(payload.channels),
        subject_template=payload.subject_template,
        body_template=payload.body_template,
        action_path=payload.action_path,
        created_at=now_utc,
        updated_at=now_utc,
    )
    db.add(campaign)
    if campaign.status == "active":
        _pull_next_check_forward(db, now_utc)
    db.commit()
    return _to_campaign_item(campaign)


@router.patch("/campaigns/{campaign_id}")
def update_campaign(campaign_id: UUID, payload: CampaignUpdate, db: DB, staff: Staff) -> CampaignItem:
    campaign = _require_campaign(db, campaign_id)
    was_active = campaign.status == "active"
    old_threshold = campaign.absence_days_threshold
    old_channels = set(campaign.channels or [])

    for field_name in payload.model_fields_set:
        value = getattr(payload, field_name)
        setattr(campaign, field_name, list(value) if field_name == "channels" else value)

    now_utc = utc_now()
    campaign.updated_at = now_utc
    added_channel = bool(set(campaign.channels or []) - old_channels)
    if campaign.status == "active" and (
        not was_active or campaign.absence_days_threshold < old_threshold or added_channel
    ):
        _pull_next_check_forward(db, now_utc)
    db.commit()
    return _to_campaign_item(campaign)


@router.get("/campaigns/{campaign_id}/audience")
def preview_audience(campaign_id: UUID, request: Request, db: DB, staff: Staff) -> AudienceResponse:
    campaign = _require_campaign(db, campaign_id)
    allowed_client_ids = set(staff_client_ids(request))
    candidates = preview_campaign_audience(db, campaign, allowed_client_ids=allowed_client_ids)
    return AudienceResponse(items=candidates)


@router.get("/deliveries")
def list_deliveries(
    request: Request,
    db: DB,
    staff: Staff,
    campaign_id: UUID | None = None,
    client_id: UUID | None = None,
    status: MessageStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DeliveryListResponse:
    allowed_client_ids = set(staff_client_ids(request))
    if not allowed_client_ids:
        return DeliveryListResponse(items=[], has_more=False)
    if client_id is not None and client_id not in allowed_client_ids:
        return DeliveryListResponse(items=[], has_more=False)

    stmt = select(Message, Campaign.name).outerjoin(Campaign, Campaign.id == Message.campaign_id)
    if client_id is not None:
        stmt = stmt.where(Message.client_id == client_id)
    else:
        stmt = stmt.where(Message.client_id.in_(allowed_client_ids))
    if campaign_id is not None:
        stmt = stmt.where(Message.campaign_id == campaign_id)
    if status is not None:
        stmt = stmt.where(Message.status == status)

    rows = db.execute(
        stmt.order_by(Message.created_at.desc(), Message.id.desc())
        .limit(limit + 1)
        .offset(offset)
    ).all()
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    if not page_rows:
        return DeliveryListResponse(items=[], has_more=False)

    message_ids = [msg.id for msg, _campaign_name in page_rows]
    attempts_by_message: dict[UUID, list[DeliveryAttemptItem]] = {}
    for attempt in db.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.message_id.in_(message_ids))
        .order_by(DeliveryAttempt.attempted_at.asc(), DeliveryAttempt.id.asc())
    ).all():
        attempts_by_message.setdefault(attempt.message_id, []).append(
            DeliveryAttemptItem(
                id=attempt.id,
                channel=attempt.channel,
                status=attempt.status,
                error_message=attempt.error_message,
                attempted_at=ensure_utc(attempt.attempted_at),
            )
        )

    items = [
        DeliveryItem(
            id=msg.id,
            client_id=msg.client_id,
            campaign_id=msg.campaign_id,
            campaign_name=campaign_name,
            system_kind=msg.system_kind,
            channel=msg.channel,
            status=msg.status,
            subject=msg.subject,
            reason_code=msg.reason_code,
            cancel_reason=msg.cancel_reason,
            sent_at=ensure_utc(msg.sent_at) if msg.sent_at is not None else None,
            created_at=ensure_utc(msg.created_at),
            attempts=attempts_by_message.get(msg.id, []),
        )
        for msg, campaign_name in page_rows
    ]
    return DeliveryListResponse(items=items, has_more=has_more)
