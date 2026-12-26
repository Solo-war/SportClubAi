from collections.abc import Callable
from datetime import datetime, timezone
import os
import re
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, BeforeValidator, ConfigDict
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from backend.common import internal, internal_headers
from backend.engagement.clock import (
    absence_days,
    ensure_utc,
    make_period_key,
    next_midnight_utc,
    utc_now,
)
from backend.engagement.db import database, upsert_insert
from backend.engagement.models import ActivitySummary, Message, ProcessedEvent


router = APIRouter(prefix="/internal/v1/events")
DB = Annotated[Session, Depends(database)]
SLEEPING_DAYS_THRESHOLD = int(os.environ.get("SLEEPING_DAYS_THRESHOLD") or 14)


def _sleeping_days_threshold() -> int:
    raw = os.environ.get("SLEEPING_DAYS_THRESHOLD")
    return int(raw) if raw else SLEEPING_DAYS_THRESHOLD

_RFC3339 = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
    r"(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def _parse_occurred_at(value: object) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Укажите дату и время со смещением")
        return value.astimezone(timezone.utc)
    if not isinstance(value, str) or not _RFC3339.fullmatch(value):
        raise ValueError("Укажите дату и время со смещением")
    try:
        return datetime.fromisoformat(value.upper()).astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("Укажите корректные дату и время") from error


Rfc3339Datetime = Annotated[datetime, BeforeValidator(_parse_occurred_at)]


class VisitConfirmedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    client_id: UUID
    visit_id: UUID
    occurred_at: Rfc3339Datetime


class IngestResult(BaseModel):
    status: Literal["processed", "duplicate"]
    cancelled_count: int
    return_prompt_created: bool


def default_has_plan_lookup(client_id: UUID) -> bool:
    """Query Training for whether the client has a current plan; fail open to False."""
    base_url = os.environ.get("TRAINING_URL", "").rstrip("/")
    if not base_url:
        return False
    try:
        response = httpx.get(
            f"{base_url}/internal/v1/clients/{client_id}/active-plan-summary",
            headers=internal_headers(),
            timeout=3,
        )
        response.raise_for_status()
        payload = response.json()
        return isinstance(payload, dict) and payload.get("has_current_plan") is True
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return False


def _create_return_prompt_if_eligible(
    db: Session,
    *,
    client_id: UUID,
    new_key: str,
    previous_last_visited_at: datetime | None,
    occurred_utc: datetime,
    now_utc: datetime,
    has_plan_lookup: Callable[[UUID], bool],
) -> bool:
    if previous_last_visited_at is None:
        return False
    break_days = int(os.environ.get("RETURN_BREAK_DAYS") or 7)
    if absence_days(previous_last_visited_at, occurred_utc) < break_days:
        return False
    if not has_plan_lookup(client_id):
        return False

    inserted_id = db.scalar(
        upsert_insert(db, Message)
        .values(
            id=uuid4(),
            client_id=client_id,
            campaign_id=None,
            system_kind="return_plan_review",
            channel="inbox",
            absence_period_key=new_key,
            status="sent",
            subject="С возвращением! Проверьте текущий план",
            body=(
                "После перерыва рекомендуем проверить актуальность текущего плана "
                "и при необходимости скорректировать нагрузку."
            ),
            action_path="/app/plans/current",
            reason_code="RETURN_AFTER_BREAK",
            cancel_reason=None,
            read_at=None,
            sent_at=now_utc,
            created_at=now_utc,
        )
        .on_conflict_do_nothing(
            index_elements=[
                Message.client_id,
                Message.system_kind,
                Message.channel,
                Message.absence_period_key,
            ],
            index_where=text("system_kind IS NOT NULL"),
        )
        .returning(Message.id)
    )
    return inserted_id is not None


def ingest_visit_confirmed(
    db: Session,
    event: VisitConfirmedEvent,
    *,
    has_plan_lookup: Callable[[UUID], bool] | None = None,
    now: datetime | None = None,
) -> IngestResult:
    """Idempotently ingest visit.confirmed and update absence tracking."""
    now_utc = utc_now(now)
    occurred_utc = ensure_utc(event.occurred_at)

    inserted_event = db.scalar(
        upsert_insert(db, ProcessedEvent)
        .values(
            event_id=event.event_id,
            event_type="visit.confirmed",
            processed_at=now_utc,
        )
        .on_conflict_do_nothing(index_elements=[ProcessedEvent.event_id])
        .returning(ProcessedEvent.event_id)
    )
    if inserted_event is None:
        db.rollback()
        return IngestResult(status="duplicate", cancelled_count=0, return_prompt_created=False)

    new_key = make_period_key(occurred_utc, event.visit_id)
    next_check = next_midnight_utc(1, occurred_utc)

    summary = db.scalar(
        select(ActivitySummary)
        .where(ActivitySummary.client_id == event.client_id)
        .with_for_update()
    )

    previous_last_visited_at: datetime | None = None
    if summary is None:
        inserted_summary = db.scalar(
            upsert_insert(db, ActivitySummary)
            .values(
                client_id=event.client_id,
                last_visit_id=event.visit_id,
                last_visited_at=occurred_utc,
                absence_period_key=new_key,
                risk_score=None,
                next_check_at=next_check,
                current_status="active",
                previous_status=None,
                returning_since=None,
            )
            .on_conflict_do_nothing(index_elements=[ActivitySummary.client_id])
            .returning(ActivitySummary.client_id)
        )
        if inserted_summary is None:
            summary = db.scalar(
                select(ActivitySummary)
                .where(ActivitySummary.client_id == event.client_id)
                .with_for_update()
            )

    if summary is not None:
        previous_last_visited_at = ensure_utc(summary.last_visited_at)
        if occurred_utc <= previous_last_visited_at:
            # Late or same-timestamp visit must never roll back state or resurrect cancelled messages.
            db.commit()
            return IngestResult(status="processed", cancelled_count=0, return_prompt_created=False)
        was_sleeping = (
            summary.current_status == "sleeping"
            or absence_days(previous_last_visited_at, occurred_utc) >= _sleeping_days_threshold()
        )
        if was_sleeping:
            summary.previous_status = "sleeping"
            summary.current_status = "active"
            summary.returning_since = occurred_utc
        else:
            summary.previous_status = summary.current_status
            summary.current_status = "active"
            summary.returning_since = None
        summary.last_visit_id = event.visit_id
        summary.last_visited_at = occurred_utc
        summary.absence_period_key = new_key
        summary.next_check_at = next_check

    cancelled_count = (
        db.execute(
            update(Message)
            .where(
                Message.client_id == event.client_id,
                Message.status == "queued",
                Message.absence_period_key != new_key,
            )
            .values(status="cancelled", cancel_reason="RETURN_VISIT_CONFIRMED")
        ).rowcount
        or 0
    )

    return_prompt_created = _create_return_prompt_if_eligible(
        db,
        client_id=event.client_id,
        new_key=new_key,
        previous_last_visited_at=previous_last_visited_at,
        occurred_utc=occurred_utc,
        now_utc=now_utc,
        has_plan_lookup=has_plan_lookup or default_has_plan_lookup,
    )

    db.commit()
    return IngestResult(
        status="processed",
        cancelled_count=cancelled_count,
        return_prompt_created=return_prompt_created,
    )


@router.post("/visit-confirmed", dependencies=[Depends(internal)])
def receive_visit_confirmed(payload: VisitConfirmedEvent, db: DB) -> IngestResult:
    return ingest_visit_confirmed(db, payload)
