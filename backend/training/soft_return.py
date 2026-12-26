"""Default-enabled soft-return plan scaling driven by Mamdani fuzzy inference."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.clock import calendar_days, ensure_utc, utc_now
from backend.common import ApiError
from backend.plan_contract import (
    CurrentPlan,
    Explanation,
    LoadChange,
    PlanOption,
    PlanSession,
    Prescription,
    SoftReturnDetails,
    ValidationInputs,
)
from backend.training.calculation import estimate_position_minutes
from backend.training.mamdani import MAMDANI_MODEL_VERSION, evaluate_mamdani
from backend.training.models import Plan, PlanOption as PlanOptionRow, PlanVersion
from backend.training.replacement import level_distance
from backend.training.validation import validate_with_review
from backend.training.visit_models import Visit
from backend.training.workout_models import WorkoutSession

RPE_LOOKBACK = timedelta(days=14)
DEFAULT_NEUTRAL_RPE = 5


def require_soft_return_base(db: Session, actor: UUID, version_id: UUID) -> PlanVersion:
    """Ensure `version_id` is the client's current active plan version."""
    version_row = db.execute(
        select(PlanVersion, Plan.current_version_id)
        .join(Plan, PlanVersion.plan_id == Plan.id)
        .where(Plan.client_id == actor, PlanVersion.id == version_id)
    ).one_or_none()
    if version_row is None:
        raise ApiError(404, "NOT_FOUND", "Версия плана не найдена")
    version, current_version_id = version_row
    if current_version_id != version_id:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")
    if version.status != "active":
        raise ApiError(409, "STALE_OPTIONS", "Для щадящего возврата нужна активная версия плана")
    return version


def confirm_soft_return_basis(db: Session, actor: UUID, version_id: UUID) -> None:
    """Re-verify at confirmation time that the soft-return base version is still current and active."""
    require_soft_return_base(db, actor, version_id)


def resolve_break_days(
    db: Session, actor: UUID, explicit_break_days: int | None, now: datetime,
) -> tuple[int | None, str | None]:
    """Resolve break days from explicit input or club-timezone calendar gaps in confirmed visits."""
    if explicit_break_days is not None:
        return explicit_break_days, "explicit"
    current_time = ensure_utc(now)
    visits = list(db.scalars(
        select(Visit)
        .where(Visit.client_id == actor)
        .order_by(Visit.visited_at.desc(), Visit.id.desc())
        .limit(2)
    ))
    if not visits:
        return None, None
    since_latest = calendar_days(visits[0].visited_at, current_time)
    if since_latest >= 1:
        return since_latest, "confirmed_visits"
    if len(visits) >= 2:
        prior_gap = calendar_days(visits[1].visited_at, visits[0].visited_at)
        if prior_gap >= 1:
            return prior_gap, "confirmed_visits"
    return None, None


def resolve_rpe(
    db: Session, actor: UUID, version_id: UUID, explicit_rpe: int | None, now: datetime,
) -> tuple[int, str]:
    """Resolve RPE from explicit input, latest workout within 14 days on `version_id`, or neutral 5."""
    if explicit_rpe is not None:
        return explicit_rpe, "explicit"
    current_time = ensure_utc(now)
    cutoff = current_time - RPE_LOOKBACK
    workouts = db.scalars(
        select(WorkoutSession)
        .where(WorkoutSession.client_id == actor, WorkoutSession.plan_version_id == version_id)
        .order_by(WorkoutSession.started_at.desc(), WorkoutSession.id.desc())
    )
    for workout in workouts:
        started_at = ensure_utc(workout.started_at)
        if started_at > current_time:
            continue
        if started_at >= cutoff and workout.rpe is not None:
            return max(1, min(10, workout.rpe)), "latest_workout"
        break
    return DEFAULT_NEUTRAL_RPE, "default_neutral"


def scale_prescription_by_k(prescription: Prescription, k_load: float) -> Prescription:
    """Scale only `duration_seconds` or `reps` by `k_load` (floor, min 1), keeping `sets` intact."""
    measure = "duration_seconds" if prescription.kind == "timed" else "reps"
    reduced = max(1, int(getattr(prescription, measure) * k_load))
    return prescription.model_copy(update={measure: reduced})


def calculate_soft_return(
    db: Session,
    current: CurrentPlan,
    version: PlanVersion,
    inputs: ValidationInputs,
    *,
    explicit_break_days: int | None = None,
    explicit_rpe: int | None = None,
    now: datetime | None = None,
) -> tuple[str, SoftReturnDetails, PlanOption | None]:
    """Compute Mamdani load reduction across all plan positions and validate safety before proposing."""
    current_time = utc_now(now)
    actor = inputs.context.client_id
    break_days, break_days_source = resolve_break_days(db, actor, explicit_break_days, current_time)
    if break_days is None:
        return (
            "needs_info",
            SoftReturnDetails(
                model_version=MAMDANI_MODEL_VERSION,
                base_version_no=version.version_no,
                break_days=None,
                break_days_source=None,
                rpe=None,
                rpe_source=None,
                k_load=None,
                activated_rules=[],
                reason_codes=["BREAK_DAYS_REQUIRED"],
                changes=[],
            ),
            None,
        )

    rpe, rpe_source = resolve_rpe(db, actor, version.id, explicit_rpe, current_time)
    mamdani = evaluate_mamdani(rpe=rpe, break_days=break_days)
    details = SoftReturnDetails(
        model_version=mamdani.model_version,
        base_version_no=version.version_no,
        break_days=break_days,
        break_days_source=break_days_source,
        rpe=rpe,
        rpe_source=rpe_source,
        k_load=mamdani.k_load,
        activated_rules=mamdani.activated_rules,
        reason_codes=[],
        changes=[],
    )
    if mamdani.k_load >= 1.0:
        details.reason_codes = ["NO_SOFT_RETURN_REDUCTION_NEEDED"]
        return "no_options", details, None

    sessions = [PlanSession.model_validate(session.model_dump()) for session in current.sessions]
    changes: list[LoadChange] = []
    for original, session in zip(current.sessions, sessions, strict=True):
        for index, position in enumerate(original.positions):
            reduced = scale_prescription_by_k(position.prescription, mamdani.k_load)
            if reduced != position.prescription:
                session.positions[index].prescription = reduced
                changes.append(
                    LoadChange(
                        item_id=position.item_id,
                        exercise_iri=position.exercise_iri,
                        display_name=position.display_name,
                        before=position.prescription,
                        after=reduced,
                    )
                )
    if not changes:
        details.reason_codes = ["NO_ADJUSTABLE_LOAD"]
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
    template_key = source.template_key if source is not None else "soft_return"
    template_level = source.template_level if source is not None else inputs.context.profile.training_level
    preferred = inputs.context.answers.preferred_session_minutes
    option = PlanOption(
        template_key=template_key,
        template_level=template_level,
        sessions=sessions,
        explanation=Explanation(
            preferred_session_minutes=preferred,
            total_preference_distance=None if preferred is None else sum(
                abs(session.estimated_total_minutes - preferred) for session in sessions
            ),
            template_level_distance=level_distance(inputs.context, template_level),
        ),
    )
    details.reason_codes = ["SOFT_RETURN_APPLIED"]
    details.changes = changes
    return "options_ready", details, option
