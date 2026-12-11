import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.common import ApiError
from backend.plan_contract import Day, Prescription
from backend.training.locking import lock_client
from backend.training.models import OperationKey, Plan, PlanItem, PlanSessionRow, PlanVersion
from backend.training.plan_requests import Actor, DB, fingerprint
from backend.training.workout_models import ExerciseResult, WorkoutSession

router = APIRouter(prefix="/api/v1/workouts")
WORKOUT_SCOPE = "record_workout"

_RFC3339 = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
    r"(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def parse_rfc3339(value: object) -> datetime:
    if not isinstance(value, str) or not _RFC3339.fullmatch(value):
        raise ValueError("Укажите дату и время со смещением")
    try:
        return datetime.fromisoformat(value.upper()).astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("Укажите корректные дату и время") from error


Rfc3339Datetime = Annotated[datetime, BeforeValidator(parse_rfc3339)]
PositiveCount = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


class ResultInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: UUID
    completed_sets: PositiveCount
    reps: PositiveCount | None = None
    duration_seconds: PositiveCount | None = None


class WorkoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_version_id: UUID
    plan_session_id: UUID
    started_at: Rfc3339Datetime
    rpe: Annotated[int, Field(strict=True, ge=0, le=10)] | None = None
    high_fatigue: StrictBool | None = None
    results: list[ResultInput] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_results(self):
        if len({result.item_id for result in self.results}) != len(self.results):
            raise ValueError("Укажите результат каждой позиции один раз")
        return self


class SavedResult(ResultInput):
    exercise_iri: str
    display_name: str | None


class SavedWorkout(BaseModel):
    workout_id: UUID
    plan_version_id: UUID
    plan_session_id: UUID
    version_no: int
    started_at: datetime
    recorded_at: datetime
    rpe: int | None
    high_fatigue: bool | None
    results: list[SavedResult]


class WorkoutPage(BaseModel):
    items: list[SavedWorkout]
    has_more: bool


class JournalPosition(BaseModel):
    item_id: UUID
    exercise_iri: str
    display_name: str | None
    prescription: Prescription


class JournalPlanSession(BaseModel):
    plan_version_id: UUID
    version_no: int
    published_at: datetime
    plan_session_id: UUID
    weekday: Day
    positions: list[JournalPosition]


class JournalPlanSessionsPage(BaseModel):
    items: list[JournalPlanSession]
    has_more: bool


def owned_plan_sessions(actor: UUID):
    return (
        select(PlanSessionRow, PlanVersion)
        .join(PlanVersion, PlanSessionRow.plan_version_id == PlanVersion.id)
        .join(Plan, PlanVersion.plan_id == Plan.id)
        .where(Plan.client_id == actor)
    )


@router.get("/plan-sessions")
def list_workout_plan_sessions(
    db: DB, actor: Actor, limit: Limit = 20, offset: Offset = 0,
) -> JournalPlanSessionsPage:
    rows = db.execute(
        owned_plan_sessions(actor)
        .order_by(PlanVersion.published_at.desc(), PlanSessionRow.sequence_no.desc(), PlanSessionRow.id.desc())
        .limit(limit + 1)
        .offset(offset)
    ).all()
    page = rows[:limit]
    positions = defaultdict(list)
    for item in db.scalars(
        select(PlanItem)
        .where(PlanItem.plan_session_id.in_([session.id for session, _ in page]))
        .order_by(PlanItem.position_no)
    ):
        positions[item.plan_session_id].append(JournalPosition(
            item_id=item.id, exercise_iri=item.exercise_iri,
            display_name=item.display_name, prescription=item.prescription,
        ))
    return JournalPlanSessionsPage(
        items=[
            JournalPlanSession(
                plan_version_id=version.id, version_no=version.version_no, published_at=version.published_at,
                plan_session_id=session.id, weekday=session.weekday, positions=positions[session.id],
            )
            for session, version in page
        ],
        has_more=len(rows) > limit,
    )


def saved_result(result: ExerciseResult, item: PlanItem) -> SavedResult:
    return SavedResult(
        item_id=result.item_id, exercise_iri=item.exercise_iri, display_name=item.display_name,
        completed_sets=result.completed_sets, reps=result.reps, duration_seconds=result.duration_seconds,
    )


def saved_workout(row: WorkoutSession, version_no: int, results: list[SavedResult]) -> SavedWorkout:
    return SavedWorkout(
        workout_id=row.id, plan_version_id=row.plan_version_id, version_no=version_no,
        plan_session_id=row.plan_session_id, started_at=row.started_at, recorded_at=row.recorded_at,
        rpe=row.rpe, high_fatigue=row.high_fatigue, results=results,
    )


def load_saved_results(db: Session, workout_ids: list[UUID]) -> dict[UUID, list[SavedResult]]:
    grouped = defaultdict(list)
    rows = db.execute(
        select(ExerciseResult, PlanItem)
        .join(PlanItem, ExerciseResult.item_id == PlanItem.id)
        .where(ExerciseResult.workout_id.in_(workout_ids))
        .order_by(ExerciseResult.sequence_no)
    )
    for result, item in rows:
        grouped[result.workout_id].append(saved_result(result, item))
    return grouped


def select_workouts(actor: UUID):
    return (
        select(WorkoutSession, PlanVersion.version_no)
        .join(PlanVersion, WorkoutSession.plan_version_id == PlanVersion.id)
        .where(WorkoutSession.client_id == actor)
    )


@router.get("")
def list_workouts(db: DB, actor: Actor, limit: Limit = 20, offset: Offset = 0) -> WorkoutPage:
    rows = db.execute(
        select_workouts(actor)
        .order_by(WorkoutSession.started_at.desc(), WorkoutSession.id.desc())
        .limit(limit + 1)
        .offset(offset)
    ).all()
    page = rows[:limit]
    results = load_saved_results(db, [row.id for row, _ in page])
    return WorkoutPage(
        items=[saved_workout(row, version_no, results[row.id]) for row, version_no in page],
        has_more=len(rows) > limit,
    )


def validated_items(db: Session, actor: UUID, payload: WorkoutInput) -> dict[UUID, PlanItem]:
    result_ids = [result.item_id for result in payload.results]
    items = {
        row.id: row for row in db.scalars(
            select(PlanItem)
            .join(PlanSessionRow, PlanItem.plan_session_id == PlanSessionRow.id)
            .join(PlanVersion, PlanSessionRow.plan_version_id == PlanVersion.id)
            .join(Plan, PlanVersion.plan_id == Plan.id)
            .where(Plan.client_id == actor, PlanItem.id.in_(result_ids))
        )
    }
    if len(items) != len(result_ids):
        raise ApiError(404, "NOT_FOUND", "Позиция плана не найдена")
    for result in payload.results:
        item = items[result.item_id]
        if item.plan_session_id != payload.plan_session_id:
            raise ApiError(422, "INVALID_INPUT", "Выбранная позиция относится к другому занятию")
        measured_kind = "timed" if result.reps is None else "reps"
        if (result.reps is None) == (result.duration_seconds is None) or measured_kind != item.prescription["kind"]:
            raise ApiError(422, "INVALID_INPUT", "Результат не соответствует типу назначения")
    return items


@router.post("", status_code=201)
def create_workout(
    payload: WorkoutInput, response: Response, db: DB, actor: Actor,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
) -> SavedWorkout:
    payload_hash = fingerprint(payload.model_dump(mode="json"))
    lock_client(db, actor)
    operation = db.get(OperationKey, (actor, WORKOUT_SCOPE, key))
    if operation:
        if operation.payload_fingerprint != payload_hash:
            raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "Ключ уже использован для другого запроса")
        row, version_no = db.execute(
            select_workouts(actor).where(WorkoutSession.id == operation.result_id)
        ).one()
        response.status_code = 200
        return saved_workout(row, version_no, load_saved_results(db, [row.id])[row.id])

    session = db.execute(owned_plan_sessions(actor).where(
        PlanVersion.id == payload.plan_version_id, PlanSessionRow.id == payload.plan_session_id,
    )).one_or_none()
    if session is None:
        raise ApiError(404, "NOT_FOUND", "Занятие плана не найдено")
    _, version = session
    if not version.published_at <= payload.started_at <= datetime.now(timezone.utc):
        raise ApiError(422, "INVALID_INPUT", "Время начала должно быть между публикацией плана и текущим временем")
    items = validated_items(db, actor, payload)

    row = WorkoutSession(
        client_id=actor, plan_version_id=version.id, plan_session_id=payload.plan_session_id,
        started_at=payload.started_at, rpe=payload.rpe, high_fatigue=payload.high_fatigue,
    )
    db.add(row)
    db.flush()
    results = [
        ExerciseResult(workout_id=row.id, sequence_no=sequence, **result.model_dump())
        for sequence, result in enumerate(payload.results, start=1)
    ]
    db.add_all(results)
    db.add(OperationKey(
        actor_id=actor, operation_scope=WORKOUT_SCOPE, key=key,
        payload_fingerprint=payload_hash, result_id=row.id,
    ))
    saved = saved_workout(row, version.version_no, [saved_result(result, items[result.item_id]) for result in results])
    db.commit()
    return saved
