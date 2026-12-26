from datetime import datetime
import math
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, Query, Request
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)
from sqlalchemy import case, select, update
from sqlalchemy.orm import Session

from backend.auth_client import (CampaignManager, StaffIdentity, check_campaign_manager, check_staff_session,
                                 fetch_campaign_scopes, require_staff_client, staff_client_ids, staff_client_metadata)
from backend.common import ApiError
from backend.engagement.campaigns import (
    AudienceCandidate,
    effective_attendance_status,
    is_early_owl_signal,
    preview_campaign_audience,
)
from backend.engagement.clock import absence_days, ensure_utc, utc_now
from backend.engagement.db import database
from backend.engagement.dss import (
    CRITERIA_KEYS,
    CampaignDraft,
    StrategyEvaluation,
    client_enabled_channels,
    channels_for_preference,
    recommend_and_save_strategy,
)
from backend.engagement.ml_predictions import Prediction, predict_staff_batch
from backend.engagement.models import ActivitySummary, Campaign, DeliveryAttempt, DeliveryPreference, Message, RetentionDecision
from backend.engagement.risk import RiskUpdateResult, apply_bayesian_risk_update, set_client_risk_prior

router = APIRouter(prefix="/api/v1/staff/engagement")
DB = Annotated[Session, Depends(database)]
Staff = Annotated[StaffIdentity, Depends(check_staff_session)]
Manager = Annotated[CampaignManager, Depends(check_campaign_manager)]

Channel = Literal["inbox", "email"]
CampaignStatus = Literal["active", "paused"]
MessageStatus = Literal["queued", "sent", "cancelled", "failed", "uncertain"]
VisitStatus = Literal["has_visits", "no_visits_yet"]
AttendanceStatus = Literal["active", "sleeping"]
RiskPreset = Literal["return_visit_confirmed", "contraindication_complaint", "custom"]
WeightProfile = Literal["balanced", "retention_priority", "custom"]


def _parse_numeric_float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Значение должно быть числом")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError("Значение должно быть конечным числом")
    return num


StrictNumber = Annotated[float, BeforeValidator(_parse_numeric_float)]


def _normalize_required_text(value: str, *, max_length: int | None, label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Заполните поле «{label}»")
    if max_length is not None and len(cleaned) > max_length:
        raise ValueError(f"Поле «{label}» не должно превышать {max_length} символов")
    return cleaned


def _normalize_subject_template(value: str) -> str:
    cleaned = _normalize_required_text(value, max_length=200, label="Заголовок сообщения")
    if "\r" in cleaned or "\n" in cleaned:
        raise ValueError("Заголовок сообщения не должен содержать переносы строк")
    return cleaned


def _normalize_action_path(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 120:
        raise ValueError("Путь действия не должен превышать 120 символов")
    if not cleaned.startswith("/") or cleaned.startswith("//") or any(ch.isspace() for ch in cleaned):
        raise ValueError("Путь действия должен начинаться с / и указывать на внутренний раздел приложения")
    return cleaned


def _normalize_channels(value: list[Channel]) -> list[Channel]:
    deduped = list(dict.fromkeys(value))
    if not deduped:
        raise ValueError("Выберите хотя бы один канал доставки")
    return deduped


class CampaignItem(BaseModel):
    id: UUID
    name: str
    owner_id: UUID | None
    scope: Literal["assigned", "club", "legacy"]
    pause_reason: str | None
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
    scope: Literal["assigned", "club"] = "assigned"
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
        return _normalize_subject_template(value)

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
    scope: Literal["assigned", "club"] | None = None
    owner_id: UUID | None = None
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
        return _normalize_subject_template(value)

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
            "scope",
            "owner_id",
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
        owner_id=campaign.owner_id,
        scope=campaign.scope,
        pause_reason=campaign.pause_reason,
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


def _require_campaign(db: Session, campaign_id: UUID, manager: CampaignManager, *, lock=False) -> Campaign:
    stmt = select(Campaign).where(Campaign.id == campaign_id)
    if manager.role != "admin":
        stmt = stmt.where(Campaign.owner_id == manager.actor_id)
    campaign = db.scalar(stmt.with_for_update() if lock else stmt)
    if campaign is None:
        raise ApiError(404, "NOT_FOUND", "Кампания не найдена")
    return campaign


@router.get("/campaigns")
def list_campaigns(db: DB, manager: Manager) -> CampaignListResponse:
    stmt = select(Campaign).order_by(Campaign.created_at.desc(), Campaign.id.desc())
    if manager.role != "admin":
        stmt = stmt.where(Campaign.owner_id == manager.actor_id)
    rows = db.scalars(stmt).all()
    return CampaignListResponse(items=[_to_campaign_item(row) for row in rows])


@router.post("/campaigns", status_code=201)
def create_campaign(payload: CampaignCreate, db: DB, manager: Manager) -> CampaignItem:
    scope = payload.scope
    if scope != ("assigned" if manager.role == "staff" else "club"):
        raise ApiError(403, "FORBIDDEN", "Недопустимая область кампании")
    now_utc = utc_now()
    campaign = Campaign(
        id=uuid4(),
        owner_id=manager.actor_id,
        scope=scope,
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
def update_campaign(campaign_id: UUID, payload: CampaignUpdate, db: DB, manager: Manager) -> CampaignItem:
    preview = _require_campaign(db, campaign_id, manager, lock=False)
    if preview.scope == "legacy":
        if manager.role != "admin" or payload.owner_id is None or payload.scope is None:
            raise ApiError(403, "FORBIDDEN", "Назначьте владельца и область кампании")
        key = (payload.owner_id, payload.scope)
        db.rollback()
        if fetch_campaign_scopes([key])[key] is None:
            raise ApiError(403, "FORBIDDEN", "Недопустимый владелец кампании")

    campaign = _require_campaign(db, campaign_id, manager, lock=True)
    adopting = campaign.scope == "legacy"
    if adopting:
        if manager.role != "admin" or payload.owner_id is None or payload.scope is None:
            raise ApiError(403, "FORBIDDEN", "Назначьте владельца и область кампании")
        campaign.pause_reason = None
        db.execute(update(Message).where(Message.campaign_id == campaign.id, Message.status == "queued")
                   .values(status="cancelled", cancel_reason="SCOPE_REVOKED"))
    elif "owner_id" in payload.model_fields_set or "scope" in payload.model_fields_set:
        raise ApiError(403, "FORBIDDEN", "Область кампании уже назначена")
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
def preview_audience(campaign_id: UUID, db: DB, manager: Manager) -> AudienceResponse:
    campaign = _require_campaign(db, campaign_id, manager)
    candidates = preview_campaign_audience(db, campaign)
    return AudienceResponse(items=candidates)


@router.get("/deliveries")
def list_deliveries(
    request: Request,
    db: DB,
    manager: Manager,
    campaign_id: UUID | None = None,
    client_id: UUID | None = None,
    status: MessageStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DeliveryListResponse:
    allowed_client_ids = set(staff_client_ids(request)) if manager.role == "staff" else None
    if allowed_client_ids is not None and (not allowed_client_ids or (client_id is not None and client_id not in allowed_client_ids)):
        return DeliveryListResponse(items=[], has_more=False)

    stmt = select(Message, Campaign.name).outerjoin(Campaign, Campaign.id == Message.campaign_id)
    if client_id is not None:
        stmt = stmt.where(Message.client_id == client_id)
    elif allowed_client_ids is not None:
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


class RetentionClientItem(BaseModel):
    client_id: UUID
    username: str | None = None
    visit_status: VisitStatus
    last_visited_at: datetime | None
    days_absent: int | None
    current_status: AttendanceStatus | None
    previous_status: AttendanceStatus | None
    is_returning: bool
    returning_since: datetime | None
    early_signal: bool
    risk_score: float | None
    risk_source: str | None
    risk_model_version: str | None
    risk_updated_at: datetime | None
    enabled_channels: list[str]
    ml_prediction: Prediction | None = None
    data_origin: str | None = None


class RetentionClientListResponse(BaseModel):
    items: list[RetentionClientItem]
    total: int
    has_more: bool


class SetPriorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["set_prior"]
    prior: StrictNumber
    risk_source: str


class BayesianUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["bayesian_update"]
    preset: RiskPreset
    evidence_ref: str | None = None
    prior: StrictNumber | None = None
    p_e_given_h: StrictNumber | None = None
    p_e_given_not_h: StrictNumber | None = None
    evidence_source: str | None = None


RiskUpdateRequest = Annotated[
    SetPriorRequest | BayesianUpdateRequest,
    Field(discriminator="operation"),
]


class RiskUpdateResponse(BaseModel):
    client_id: UUID
    operation: Literal["set_prior", "bayesian_update"]
    evidence_key: str
    prior_score: float | None
    risk_score: float
    risk_source: str
    risk_model_version: str
    risk_updated_at: datetime
    current_status: AttendanceStatus
    previous_status: AttendanceStatus | None
    is_returning: bool
    early_signal: bool = False


class RecommendStrategyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weight_profile: WeightProfile = "balanced"
    custom_weights: tuple[StrictNumber, StrictNumber, StrictNumber, StrictNumber] | None = None
    include_unavailable_demo_channels: StrictBool = False

    @field_validator("custom_weights", mode="before")
    @classmethod
    def _normalize_custom_weights(cls, value: object) -> object:
        if isinstance(value, dict):
            if set(value.keys()) != set(CRITERIA_KEYS):
                raise ValueError("custom_weights должен содержать все 4 критерия")
            return tuple(value[key] for key in CRITERIA_KEYS)
        return value

    @model_validator(mode="after")
    def _validate_weights(self) -> "RecommendStrategyRequest":
        if self.weight_profile == "custom":
            if self.custom_weights is None:
                raise ValueError("Укажите custom_weights для профиля custom")
            if any(weight < 0.0 for weight in self.custom_weights):
                raise ValueError("Веса критериев не могут быть отрицательными")
            if abs(sum(self.custom_weights) - 1.0) > 1e-6:
                raise ValueError("Сумма весов custom_weights должна быть равна 1.0")
        elif self.custom_weights is not None:
            raise ValueError("custom_weights допустим только при weight_profile='custom'")
        return self


class StrategyRecommendationResponse(BaseModel):
    decision_id: UUID
    client_id: UUID
    weight_profile: str
    weights: dict[str, float]
    available_channels: list[str]
    recommended_strategy: str | None
    close_call: bool
    leader_changes_under_alt_weights: bool
    pareto_ids: list[str]
    ranked: list[StrategyEvaluation]
    excluded: list[StrategyEvaluation]
    suggested_campaign_draft: CampaignDraft | None
    model_version: str
    created_at: datetime


class DecisionHistoryItem(BaseModel):
    decision_id: UUID
    client_id: UUID
    staff_id: UUID
    weight_profile: str
    weights: dict[str, float]
    available_channels: list[str]
    pareto_ids: list[str]
    ranked: list[StrategyEvaluation]
    excluded: list[StrategyEvaluation]
    recommended_strategy: str | None
    close_call: bool
    model_version: str
    created_at: datetime


class DecisionHistoryResponse(BaseModel):
    items: list[DecisionHistoryItem]


def _build_retention_client_item(
    db: Session,
    client_id: UUID,
    summary: ActivitySummary | None,
    now_utc: datetime,
    enabled_channels: list[str] | None = None,
) -> RetentionClientItem:
    if enabled_channels is None:
        enabled_channels = client_enabled_channels(db, client_id)
    if summary is None:
        return RetentionClientItem(
            client_id=client_id,
            visit_status="no_visits_yet",
            last_visited_at=None,
            days_absent=None,
            current_status=None,
            previous_status=None,
            is_returning=False,
            returning_since=None,
            early_signal=False,
            risk_score=None,
            risk_source=None,
            risk_model_version=None,
            risk_updated_at=None,
            enabled_channels=enabled_channels,
        )

    days = absence_days(summary.last_visited_at, now_utc)
    current_status, is_returning = effective_attendance_status(summary, now_utc)
    return RetentionClientItem(
        client_id=client_id,
        visit_status="has_visits",
        last_visited_at=ensure_utc(summary.last_visited_at),
        days_absent=days,
        current_status=current_status,
        previous_status=summary.previous_status,
        is_returning=is_returning,
        returning_since=(
            ensure_utc(summary.returning_since)
            if is_returning and summary.returning_since is not None
            else None
        ),
        early_signal=is_early_owl_signal(days, summary.risk_score),
        risk_score=summary.risk_score,
        risk_source=summary.risk_source,
        risk_model_version=summary.risk_model_version,
        risk_updated_at=ensure_utc(summary.risk_updated_at) if summary.risk_updated_at is not None else None,
        enabled_channels=enabled_channels,
    )


def _to_risk_response(db: Session, client_id: UUID, result: RiskUpdateResult) -> RiskUpdateResponse:
    summary = db.get(ActivitySummary, client_id)
    if summary is not None:
        current_status, is_returning = effective_attendance_status(summary, result.risk_updated_at)
        previous_status = summary.previous_status
        early_signal = is_early_owl_signal(
            absence_days(summary.last_visited_at, result.risk_updated_at),
            result.risk_score,
        )
    else:
        current_status = result.current_status
        previous_status = result.previous_status
        is_returning = (
            result.current_status == "active"
            and result.previous_status == "sleeping"
            and result.returning_since is not None
        )
        early_signal = False
    return RiskUpdateResponse(
        client_id=result.client_id,
        operation=result.operation,
        evidence_key=result.evidence_key,
        prior_score=result.prior_score,
        risk_score=result.risk_score,
        risk_source=result.risk_source,
        risk_model_version=result.risk_model_version,
        risk_updated_at=ensure_utc(result.risk_updated_at),
        current_status=current_status,
        previous_status=previous_status,
        is_returning=is_returning,
        early_signal=early_signal,
    )


@router.get("/clients", response_model_exclude_unset=True)
def list_retention_clients(
    request: Request, db: DB, staff: Staff,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    q: Annotated[str, Query(max_length=100)] = "",
) -> RetentionClientListResponse:
    """List a page of assigned clients, including clients without visits."""
    assigned, origins, labels = staff_client_metadata(request)
    assigned_ids = list(dict.fromkeys(assigned))
    query = q.strip().casefold()
    if query:
        assigned_ids = [cid for cid in assigned_ids
                        if query in str(cid) or query in labels.get(cid, "").casefold()]
    total = len(assigned_ids)
    if offset >= total:
        return RetentionClientListResponse(items=[], total=total, has_more=False)
    now_utc = utc_now()
    summaries = {
        row.client_id: row
        for row in db.scalars(
            select(ActivitySummary).where(ActivitySummary.client_id.in_(assigned_ids))
        ).all()
    }
    assigned_ids.sort(key=lambda cid: (
        -(absence_days(summaries[cid].last_visited_at, now_utc) if cid in summaries else -1), str(cid),
    ))
    page_ids = assigned_ids[offset:offset + limit]
    predictions = predict_staff_batch(page_ids, now_utc)
    preferences = {row.client_id: row for row in db.scalars(
        select(DeliveryPreference).where(DeliveryPreference.client_id.in_(page_ids))
    ).all()}
    items = [
        _build_retention_client_item(db, cid, summaries.get(cid), now_utc,
                                     channels_for_preference(preferences.get(cid)))
        for cid in page_ids
    ]
    for item in items:
        if item.client_id in labels:
            item.username = labels[item.client_id]
        if origins.get(item.client_id) is not None:
            item.data_origin = origins[item.client_id]
        if item.client_id in predictions:
            item.ml_prediction = predictions[item.client_id]
    return RetentionClientListResponse(items=items, total=total, has_more=offset + limit < total)


@router.post("/clients/{client_id}/risk")
def update_client_risk(
    client_id: UUID,
    payload: RiskUpdateRequest,
    request: Request,
    db: DB,
    staff: Staff,
) -> RiskUpdateResponse:
    """Set baseline risk prior or apply duplicate-safe Bayesian risk update for an assigned client."""
    require_staff_client(request, client_id)
    if isinstance(payload, SetPriorRequest):
        result = set_client_risk_prior(
            db,
            client_id=client_id,
            staff_id=staff.actor_id,
            prior=payload.prior,
            risk_source=payload.risk_source,
        )
    else:
        result = apply_bayesian_risk_update(
            db,
            client_id=client_id,
            staff_id=staff.actor_id,
            preset=payload.preset,
            evidence_ref=payload.evidence_ref,
            prior=payload.prior,
            p_e_given_h=payload.p_e_given_h,
            p_e_given_not_h=payload.p_e_given_not_h,
            evidence_source=payload.evidence_source,
        )
    return _to_risk_response(db, client_id, result)


@router.post("/clients/{client_id}/recommend-strategy")
def recommend_client_strategy(
    client_id: UUID,
    request: Request,
    db: DB,
    staff: Staff,
    payload: Annotated[RecommendStrategyRequest | None, Body()] = None,
) -> StrategyRecommendationResponse:
    """Evaluate retention strategies via DSS for an assigned client and persist a decision snapshot."""
    require_staff_client(request, client_id)
    effective_payload = payload or RecommendStrategyRequest()
    try:
        decision, result = recommend_and_save_strategy(
            db,
            client_id=client_id,
            staff_id=staff.actor_id,
            weight_profile=effective_payload.weight_profile,
            custom_weights=effective_payload.custom_weights,
            include_unavailable_demo_channels=effective_payload.include_unavailable_demo_channels,
        )
    except ValueError as exc:
        raise ApiError(422, "INVALID_INPUT", str(exc)) from exc

    return StrategyRecommendationResponse(
        decision_id=decision.id,
        client_id=decision.client_id,
        weight_profile=result.weight_profile,
        weights=dict(result.weights),
        available_channels=list(result.available_channels),
        recommended_strategy=result.recommended_strategy,
        close_call=result.close_call,
        leader_changes_under_alt_weights=result.leader_changes_under_alt_weights,
        pareto_ids=list(result.pareto_ids),
        ranked=list(result.ranked),
        excluded=list(result.excluded),
        suggested_campaign_draft=result.suggested_campaign_draft,
        model_version=result.model_version,
        created_at=ensure_utc(decision.created_at),
    )


@router.get("/clients/{client_id}/decisions")
def list_client_decisions(
    client_id: UUID,
    request: Request,
    db: DB,
    staff: Staff,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
) -> DecisionHistoryResponse:
    """List persisted DSS retention strategy snapshots for an assigned client (newest first)."""
    require_staff_client(request, client_id)
    rows = db.scalars(
        select(RetentionDecision)
        .where(RetentionDecision.client_id == client_id)
        .order_by(RetentionDecision.created_at.desc(), RetentionDecision.id.desc())
        .limit(limit)
    ).all()
    items = [
        DecisionHistoryItem(
            decision_id=row.id,
            client_id=row.client_id,
            staff_id=row.staff_id,
            weight_profile=row.weight_profile,
            weights=dict(row.weights or {}),
            available_channels=list(row.available_channels or []),
            pareto_ids=list(row.pareto_ids or []),
            ranked=[StrategyEvaluation.model_validate(item) for item in (row.ranked_results or [])],
            excluded=[
                StrategyEvaluation.model_validate(item)
                for item in (row.candidates_snapshot or [])
                if item.get("excluded")
            ],
            recommended_strategy=row.recommended_strategy,
            close_call=bool(row.close_call),
            model_version=row.model_version,
            created_at=ensure_utc(row.created_at),
        )
        for row in rows
    ]
    return DecisionHistoryResponse(items=items)
