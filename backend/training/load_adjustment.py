import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.common import ApiError
from backend.plan_contract import (
    SYNTHETIC_CATALOG_SOURCE, CurrentPlan, Explanation, LoadAdjustmentDetails, LoadChange, PlanOption, PlanSession, Prescription,
    ValidationInputs,
)
from backend.training.calculation import estimate_position_minutes
from backend.training.models import Plan, PlanOption as PlanOptionRow, PlanVersion
from backend.training.replacement import level_distance
from backend.training.validation import require_current_context, validate_with_review
from backend.training.workout_models import ExerciseResult, WorkoutSession


@dataclass(frozen=True)
class LoadPolicy:
    version: str
    maximum_age: timedelta
    rpe_threshold: int
    retained_percentage: int


# D06 remains open. These values apply to the explicitly enabled demo scenario.
DEMO_POLICY = LoadPolicy("demo-1", timedelta(days=7), 8, 80)


@dataclass(frozen=True)
class LoadSignal:
    status: Literal["adjust", "needs_info", "no_options"]
    reason_codes: list[str]


def load_adjustment_enabled() -> bool:
    return (os.environ.get("LOAD_ADJUSTMENT_POLICY") == "demo"
            and os.environ.get("PLAN_CATALOG_SOURCE") == SYNTHETIC_CATALOG_SOURCE)


def require_demo_policy() -> LoadPolicy:
    if not load_adjustment_enabled():
        raise ApiError(409, "LOAD_ADJUSTMENT_DISABLED", "Демонстрационный пересмотр нагрузки отключён")
    return DEMO_POLICY


def check_adjustment_inputs(inputs: ValidationInputs) -> None:
    if inputs.catalog.source != SYNTHETIC_CATALOG_SOURCE:
        raise ApiError(409, "LOAD_ADJUSTMENT_DISABLED", "Для демонстрационного пересмотра нужен учебный каталог")
    # Catalog may have answered against a questionnaire revision that has since changed.
    require_current_context(inputs)


def evaluate_load_signal(
    workout: WorkoutSession, current_version: UUID, now: datetime, policy: LoadPolicy = DEMO_POLICY,
) -> LoadSignal:
    if workout.plan_version_id != current_version or workout.started_at > now:
        return LoadSignal("no_options", ["WORKOUT_NOT_CURRENT"])
    if now - workout.started_at > policy.maximum_age:
        return LoadSignal("no_options", ["WORKOUT_TOO_OLD"])

    reason_codes = []
    if workout.rpe is not None and workout.rpe >= policy.rpe_threshold:
        reason_codes.append("HIGH_RPE")
    if workout.high_fatigue is True:
        reason_codes.append("HIGH_FATIGUE")
    if reason_codes:
        return LoadSignal("adjust", reason_codes)
    if workout.rpe is None and workout.high_fatigue is None:
        return LoadSignal("needs_info", ["LOAD_SIGNALS_UNKNOWN"])
    return LoadSignal("no_options", ["NO_LOAD_SIGNAL"])


def reduce_prescription(prescription: Prescription, policy: LoadPolicy = DEMO_POLICY) -> Prescription:
    measure = "duration_seconds" if prescription.kind == "timed" else "reps"
    reduced = max(1, getattr(prescription, measure) * policy.retained_percentage // 100)
    return prescription.model_copy(update={measure: reduced})


def require_adjustment_basis(
    db: Session, actor: UUID, version_id: UUID, workout_id: UUID,
) -> tuple[PlanVersion, WorkoutSession]:
    version_row = db.execute(
        select(PlanVersion, Plan.current_version_id)
        .join(Plan, PlanVersion.plan_id == Plan.id)
        .where(Plan.client_id == actor, PlanVersion.id == version_id)
    ).one_or_none()
    workout = db.scalar(select(WorkoutSession).where(
        WorkoutSession.client_id == actor, WorkoutSession.id == workout_id,
    ))
    if version_row is None or workout is None:
        raise ApiError(404, "NOT_FOUND", "Тренировка или версия плана не найдена")
    version, current_version_id = version_row
    if current_version_id != version_id:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")
    if version.status != "active":
        raise ApiError(409, "STALE_OPTIONS", "Для пересмотра нагрузки нужна активная версия плана")

    latest = db.scalar(
        select(WorkoutSession.id)
        .where(WorkoutSession.client_id == actor, WorkoutSession.plan_version_id == version_id)
        .order_by(WorkoutSession.started_at.desc(), WorkoutSession.id.desc())
        .limit(1)
    )
    if latest != workout_id:
        raise ApiError(409, "STALE_OPTIONS", "Для пересмотра выберите последнюю тренировку текущей версии плана")
    return version, workout


def confirm_adjustment_basis(db: Session, actor: UUID, version_id: UUID, workout_id: UUID, policy_version: str) -> None:
    policy = require_demo_policy()
    _, workout = require_adjustment_basis(db, actor, version_id, workout_id)
    signal = evaluate_load_signal(workout, version_id, datetime.now(timezone.utc), policy)
    if policy.version != policy_version or signal.status != "adjust":
        raise ApiError(409, "STALE_OPTIONS", "Основание пересмотра изменилось. Пересчитайте вариант")


def calculate_adjustment(
    db: Session, current: CurrentPlan, version: PlanVersion, workout: WorkoutSession,
    inputs: ValidationInputs, policy: LoadPolicy,
) -> tuple[str, LoadAdjustmentDetails, PlanOption | None]:
    signal = evaluate_load_signal(workout, version.id, datetime.now(timezone.utc), policy)
    details = LoadAdjustmentDetails(
        policy_version=policy.version, workout_id=workout.id, base_version_no=version.version_no,
        started_at=workout.started_at, rpe=workout.rpe, high_fatigue=workout.high_fatigue,
        reason_codes=signal.reason_codes, changes=[],
    )
    if signal.status != "adjust":
        return signal.status, details, None

    logged_items = set(db.scalars(select(ExerciseResult.item_id).where(ExerciseResult.workout_id == workout.id)))
    sessions = [PlanSession.model_validate(session.model_dump()) for session in current.sessions]
    changes = []
    for original, session in zip(current.sessions, sessions, strict=True):
        for index, position in enumerate(original.positions):
            if position.item_id not in logged_items:
                continue
            reduced = reduce_prescription(position.prescription, policy)
            if reduced != position.prescription:
                session.positions[index].prescription = reduced
                changes.append(LoadChange(
                    item_id=position.item_id, exercise_iri=position.exercise_iri, display_name=position.display_name,
                    before=position.prescription, after=reduced,
                ))
    if not changes:
        details.reason_codes.append("NO_ADJUSTABLE_LOAD")
        return "no_options", details, None

    validation = validate_with_review(db, inputs, sessions)
    if validation.result != "passed":
        details.reason_codes.extend(validation.reason_codes)
        return "no_options", details, None

    estimates = {candidate.exercise_iri: candidate.estimated_position_minutes for candidate in inputs.catalog.candidates}
    for session, minutes in zip(sessions, validation.estimated_session_minutes, strict=True):
        session.estimated_total_minutes = minutes
        for position in session.positions:
            position.estimated_position_minutes = estimate_position_minutes(
                position.prescription, estimates[position.exercise_iri],
            )

    source = db.get(PlanOptionRow, version.source_option_id)
    preferred = inputs.context.answers.preferred_session_minutes
    option = PlanOption(
        template_key=source.template_key, template_level=source.template_level, sessions=sessions,
        explanation=Explanation(
            preferred_session_minutes=preferred,
            total_preference_distance=None if preferred is None else sum(
                abs(session.estimated_total_minutes - preferred) for session in sessions
            ),
            template_level_distance=level_distance(inputs.context, source.template_level),
        ),
    )
    details.changes = changes
    return "options_ready", details, option
