from collections import defaultdict
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter
from pydantic import ValidationError
from sqlalchemy import select

from backend.common import ApiError
from backend.plan_contract import (
    CurrentPlan, CurrentPlanResult, CurrentPosition, CurrentSession, Explanation, RevalidateRequest,
    RevalidationResult,
)
from backend.training.locking import lock_client
from backend.training.models import Plan, PlanExecutionCheck, PlanItem, PlanOption, PlanSessionRow, PlanVersion
from backend.training.plan_requests import Actor, DB
from backend.training.validation import load_validation_inputs, validate_with_review

router = APIRouter(prefix="/api/v1/plans/current")


def snapshot(db, actor):
    plan = db.scalar(select(Plan).where(Plan.client_id == actor))
    if plan is None or plan.current_version_id is None:
        return None, None
    version = db.get(PlanVersion, plan.current_version_id)
    sessions = list(db.scalars(select(PlanSessionRow).where(
        PlanSessionRow.plan_version_id == version.id,
    ).order_by(PlanSessionRow.sequence_no)))
    items = db.scalars(select(PlanItem).where(
        PlanItem.plan_session_id.in_([session.id for session in sessions]),
    ).order_by(PlanItem.position_no))
    grouped = defaultdict(list)
    for item in items:
        grouped[item.plan_session_id].append(CurrentPosition(
            item_id=item.id, exercise_iri=item.exercise_iri, display_name=item.display_name,
            slot_focus=item.slot_focus, estimated_position_minutes=item.estimated_position_minutes,
            prescription=item.prescription,
        ))
    check = db.get(PlanExecutionCheck, version.id)
    option = db.get(PlanOption, version.source_option_id) if version.source_option_id else None
    explanation = None
    if option is not None and option.explanation:
        try:
            explanation = Explanation.model_validate(option.explanation)
        except ValidationError:
            explanation = None
    data = CurrentPlan(
        plan_id=plan.id, plan_version_id=version.id, version_no=version.version_no,
        version_status=version.status, execution_allowed=False, blocked_reason=None, reason_codes=[],
        sessions=[
            CurrentSession(session_id=session.id, weekday=session.weekday,
                           overhead_minutes=session.overhead_minutes,
                           estimated_total_minutes=session.estimated_total_minutes,
                           positions=grouped[session.id])
            for session in sessions
        ],
        explanation=explanation,
    )
    saved = {
        "token": check.check_token if check else None,
        "versions": dict(check.checked_input_versions if check else version.input_versions),
        "result": check.result if check else "passed",
        "reasons": list(check.reason_codes if check else []),
        "durations": list(check.estimated_session_minutes if check else []),
    }
    return data, saved


def blocked(plan, reason, codes=()):
    plan.execution_allowed = False
    plan.blocked_reason = reason
    plan.reason_codes = list(codes)


@router.get("")
def get_current(db: DB, actor: Actor) -> CurrentPlanResult:
    plan, saved = snapshot(db, actor)
    if plan is None:
        return CurrentPlanResult(current=None)
    db.rollback()
    if plan.version_status == "paused":
        blocked(plan, "PLAN_PAUSED", saved["reasons"])
        return CurrentPlanResult(current=plan)
    try:
        inputs = load_validation_inputs(actor, plan.sessions)
    except ApiError as error:
        reason = "PROFILE_INCOMPLETE" if error.payload["error"]["code"] == "PROFILE_INCOMPLETE" else "CHECK_UNAVAILABLE"
        blocked(plan, reason)
    else:
        if saved["versions"] != inputs.versions.model_dump(mode="json") or saved["result"] != "passed":
            blocked(plan, "REVALIDATION_REQUIRED", saved["reasons"])
        else:
            plan.execution_allowed = True
            for session, duration in zip(plan.sessions, saved["durations"]):
                session.checked_estimated_total_minutes = duration
    return CurrentPlanResult(current=plan)


@router.post("/revalidate")
def revalidate(payload: RevalidateRequest, db: DB, actor: Actor) -> RevalidationResult:
    plan, saved = snapshot(db, actor)
    if plan is None or plan.plan_version_id != payload.plan_version_id:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")
    db.rollback()
    inputs = load_validation_inputs(actor, plan.sessions)
    validation = validate_with_review(db, inputs, plan.sessions)
    lock_client(db, actor)
    current = db.scalar(select(Plan).where(Plan.client_id == actor))
    if current.current_version_id != payload.plan_version_id:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")
    check = db.get(PlanExecutionCheck, payload.plan_version_id)
    if (check.check_token if check else None) != saved["token"]:
        raise ApiError(409, "STALE_OPTIONS", "План уже проверен другим запросом. Повторите проверку")
    version = db.get(PlanVersion, payload.plan_version_id)
    if validation.result == "conflict":
        version.status = "paused"
        version.paused_reason = "KNOWN_CONTRAINDICATION"
    if check is None:
        check = PlanExecutionCheck(plan_version_id=version.id)
        db.add(check)
    check.check_token = uuid4()
    check.checked_input_versions = inputs.versions.model_dump(mode="json")
    check.result = validation.result
    check.reason_codes = validation.reason_codes
    check.estimated_session_minutes = validation.estimated_session_minutes
    check.checked_at = datetime.now(timezone.utc)
    allowed = version.status == "active" and validation.result == "passed"
    reason = "PLAN_PAUSED" if version.status == "paused" else None if allowed else "REVALIDATION_REQUIRED"
    result = RevalidationResult(
        plan_id=version.plan_id, plan_version_id=version.id, version_status=version.status,
        result=validation.result, execution_allowed=allowed, blocked_reason=reason,
        reason_codes=validation.reason_codes,
    )
    db.commit()
    return result
