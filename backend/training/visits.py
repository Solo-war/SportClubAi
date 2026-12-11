from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from backend.common import ApiError
from backend.training.clients import StaffIdentity, check_staff_session, require_staff_client
from backend.training.db import database
from backend.training.models import OperationKey
from backend.training.plan_requests import fingerprint
from backend.training.timestamps import Rfc3339Datetime
from backend.training.visit_models import OutboxEvent, Visit


router = APIRouter(prefix="/api/v1/staff/training/clients")
DB = Annotated[Session, Depends(database)]
Staff = Annotated[StaffIdentity, Depends(check_staff_session)]
OperationHeader = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]
SCOPE = "confirm_visit"


class ConfirmVisit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visited_at: Rfc3339Datetime


class VisitItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    visit_id: UUID = Field(validation_alias="id")
    client_id: UUID
    visited_at: datetime
    recorded_at: datetime


class VisitPage(BaseModel):
    items: list[VisitItem]
    has_more: bool
    last_visited_at: datetime | None


@router.get("/{client_id}/visits")
def list_visits(
    client_id: UUID, request: Request, db: DB, staff: Staff,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> VisitPage:
    require_staff_client(request, client_id)
    history = select(Visit).where(Visit.client_id == client_id)
    latest = history.with_only_columns(Visit.visited_at).order_by(Visit.visited_at.desc()).limit(1).subquery()
    page = history.order_by(Visit.visited_at.desc(), Visit.id.desc()).limit(limit + 1).offset(offset).subquery()
    page_visit = aliased(Visit, page)
    # One snapshot supplies the page and its latest fact, including when the offset is beyond the history.
    rows = db.execute(
        select(page_visit, latest.c.visited_at.label("last_visited_at"))
        .select_from(latest.outerjoin(page, true()))
        .order_by(page_visit.visited_at.desc(), page_visit.id.desc())
    ).all()
    return VisitPage(
        items=[VisitItem.model_validate(visit) for visit, _ in rows[:limit] if visit is not None],
        has_more=len(rows) > limit,
        last_visited_at=rows[0].last_visited_at if rows else None,
    )


@router.post("/{client_id}/visits", status_code=201)
def confirm_visit(
    client_id: UUID, payload: ConfirmVisit, request: Request, response: Response, db: DB, staff: Staff, key: OperationHeader,
) -> VisitItem:
    require_staff_client(request, client_id)
    payload_hash = fingerprint({"client_id": client_id, "visited_at": payload.visited_at})
    visit_id = uuid4()
    reservation = (
        insert(OperationKey)
        .values(actor_id=staff.actor_id, operation_scope=SCOPE, key=key, payload_fingerprint=payload_hash, result_id=visit_id)
        .on_conflict_do_nothing(index_elements=[OperationKey.actor_id, OperationKey.operation_scope, OperationKey.key])
        .returning(OperationKey.result_id)
    )
    if db.scalar(reservation) is None:
        saved = db.get(OperationKey, (staff.actor_id, SCOPE, key))
        if saved.payload_fingerprint != payload_hash:
            raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "Ключ уже использован для другого запроса")
        visit = db.execute(select(Visit).where(Visit.id == saved.result_id, Visit.client_id == client_id)).scalar_one()
        response.status_code = 200
        return VisitItem.model_validate(visit)

    if payload.visited_at > datetime.now(timezone.utc):
        raise ApiError(422, "INVALID_INPUT", "Укажите время визита в прошлом", (
            {"field": "visited_at", "code": "FUTURE_DATETIME"},
        ))

    visit = Visit(id=visit_id, client_id=client_id, staff_id=staff.actor_id, visited_at=payload.visited_at)
    db.add(visit)
    db.flush()
    event_id = uuid4()
    db.add(OutboxEvent(id=event_id, visit_id=visit_id, event_type="visit.confirmed", payload={
        "event_id": str(event_id),
        "client_id": str(client_id),
        "visit_id": str(visit_id),
        "occurred_at": visit.visited_at.isoformat(),
    }))
    db.commit()
    return VisitItem.model_validate(visit)
