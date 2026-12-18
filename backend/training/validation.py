from uuid import UUID

from sqlalchemy.orm import Session

from backend.catalog.client import evaluate_candidates
from backend.common import ApiError
from backend.plan_contract import (
    CatalogEvaluation, InputVersions, PlanContext, PlanSession, PlanValidation, Slot,
    ValidationInputs,
)
from backend.training.calculation import minimum_position_seconds, position_diagnostic
from backend.training.clients import fetch_plan_context
from backend.training.review_evidence import apply_review_evidence
from backend.training.templates import TemplateLoadError, load_template_version

POLICY_VERSION = "plan-mvp-2"


def load_validation_inputs(actor: UUID, sessions: list[PlanSession]) -> ValidationInputs:
    context = fetch_plan_context(actor)
    if context.readiness != "ready":
        raise ApiError(409, "PROFILE_INCOMPLETE", "Завершите или отмените черновик анкеты")
    iris = sorted({position.exercise_iri for session in sessions for position in session.positions})
    catalog = evaluate_candidates(iris, context.answers.limitation_iris, context.context_version)
    try:
        template_version = load_template_version()
    except TemplateLoadError as error:
        raise ApiError(503, "TEMPLATE_CATALOG_INVALID", "Каталог шаблонов временно недоступен") from error
    return ValidationInputs(
        context=context, catalog=catalog,
        versions=InputVersions(
            context_version=context.context_version, profile_version=context.profile_version,
            catalog_version=catalog.catalog_version,
            template_version=template_version,
            evaluation_policy_version=POLICY_VERSION,
            dataset_origin=catalog.dataset_origin,
        ),
    )


def require_current_context(inputs: ValidationInputs) -> None:
    current = fetch_plan_context(inputs.context.client_id)
    if (current.readiness != "ready" or current.context_version != inputs.versions.context_version
            or current.profile_version != inputs.versions.profile_version):
        raise ApiError(409, "STALE_OPTIONS", "Анкета изменилась. Пересчитайте варианты")


def validate_with_review(db: Session, inputs: ValidationInputs, sessions: list[PlanSession]) -> PlanValidation:
    catalog = apply_review_evidence(db, inputs.context, inputs.catalog)
    return validate_saved_plan(inputs.context, sessions, catalog)


def validate_saved_plan(context: PlanContext, sessions: list[PlanSession], catalog: CatalogEvaluation) -> PlanValidation:
    answers = context.answers
    candidates = {candidate.exercise_iri: candidate for candidate in catalog.candidates}
    reasons = set()
    durations = []
    weekdays = [session.weekday for session in sessions]
    if (len(sessions) != answers.sessions_per_week or len(set(weekdays)) != len(weekdays)
            or not set(weekdays) <= set(answers.available_weekdays)):
        reasons.add("INVALID_SCHEDULE")

    for session in sessions:
        total_seconds = session.overhead_minutes * 60
        complete_duration = True
        for position in session.positions:
            if position.slot_focus != answers.goal_code:
                reasons.add("GOAL_MISMATCH")
            slot = Slot(slot_focus=position.slot_focus, exercise_pool_iris=[position.exercise_iri],
                        prescription=position.prescription)
            candidate = candidates.get(position.exercise_iri)
            diagnostic = position_diagnostic(context, slot, candidate, position.exercise_iri)
            if diagnostic:
                reasons.add(diagnostic.code)
            minutes = candidate.estimated_position_minutes if candidate else None
            if minutes is None:
                complete_duration = False
            total_seconds += minimum_position_seconds(position.prescription, minutes)
        if not session.positions:
            reasons.add("EMPTY_PLAN")
        if total_seconds > answers.max_session_minutes * 60:
            reasons.add("SESSION_TIME_LIMIT_EXCEEDED")
        durations.append((total_seconds + 59) // 60 if complete_duration else None)
    if not sessions:
        reasons.add("EMPTY_PLAN")
    return PlanValidation(
        result="conflict" if "KNOWN_CONTRAINDICATION" in reasons else "not_eligible" if reasons else "passed",
        reason_codes=sorted(reasons), estimated_session_minutes=durations,
    )
