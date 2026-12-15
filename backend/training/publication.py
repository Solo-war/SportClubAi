from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Response
from sqlalchemy import select

from backend.common import ApiError
from backend.plan_contract import ConfirmRequest, PlanSession, PublicationResult
from backend.training.load_adjustment import check_adjustment_inputs, confirm_adjustment_basis
from backend.training.locking import lock_client
from backend.training.models import (
    OperationKey, Plan, PlanExecutionCheck, PlanItem, PlanOption, PlanSessionRow, PlanVersion,
)
from backend.training.plan_requests import Actor, DB, fingerprint, owned_request
from backend.training.soft_return import confirm_soft_return_basis
from backend.training.validation import load_validation_inputs, require_current_context, validate_with_review

router = APIRouter(prefix="/api/v1/plans/requests")


def published_result(db, version):
    return PublicationResult(
        plan_id=version.plan_id, plan_version_id=version.id, version_status=version.status,
    )


def confirmation(db, actor, request_id, option_id, key, payload_hash, base_plan_version_id=None):
    request = owned_request(db, request_id, actor)
    option = db.scalar(select(PlanOption).where(
        PlanOption.id == option_id, PlanOption.request_id == request_id,
    ))
    if option is None:
        raise ApiError(404, "NOT_FOUND", "Вариант не найден")
    operation = db.get(OperationKey, (actor, "confirm", key))
    if operation and operation.payload_fingerprint != payload_hash:
        raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "Ключ уже использован для другого запроса")
    if request.base_plan_version_id != base_plan_version_id:
        raise ApiError(422, "MODE_FIELDS_INVALID", "Проверьте исходную версию расчёта")
    if operation:
        version = db.get(PlanVersion, operation.result_id)
        return request, option, published_result(db, version)
    if request.confirmed_option_id:
        if request.confirmed_option_id != option_id:
            raise ApiError(409, "REQUEST_ALREADY_CONFIRMED", "Другой вариант этого расчёта уже подтверждён")
        version = db.scalar(select(PlanVersion).where(PlanVersion.source_option_id == option_id))
        return request, option, published_result(db, version)
    return request, option, None


def record_operation(db, actor, key, payload_hash, version_id):
    existing = db.get(OperationKey, (actor, "confirm", key))
    if existing is None:
        db.add(OperationKey(actor_id=actor, operation_scope="confirm", key=key,
                            payload_fingerprint=payload_hash, result_id=version_id))


def persist_version(db, actor, request, option, inputs, validation):
    previous = None
    target = None
    if request.base_plan_version_id is None:
        plan = Plan(client_id=actor)
        db.add(plan)
        db.flush()
    else:
        previous = db.get(PlanVersion, request.base_plan_version_id)
        plan = db.get(Plan, previous.plan_id)
        if request.mode == "replace_item":
            source = db.get(PlanItem, request.item_id)
            source_session = db.get(PlanSessionRow, source.plan_session_id)
            target = (source_session.sequence_no, source.position_no)
    version = PlanVersion(
        plan_id=plan.id, version_no=previous.version_no + 1 if previous else 1,
        previous_version_id=previous.id if previous else None,
        source_option_id=option.id, status="active",
        input_versions=inputs.versions.model_dump(mode="json"),
    )
    db.add(version)
    db.flush()
    for sequence, snapshot in enumerate(option.snapshot, start=1):
        session = PlanSessionRow(
            plan_version_id=version.id, sequence_no=sequence,
            weekday=snapshot["weekday"], overhead_minutes=snapshot["overhead_minutes"],
            estimated_total_minutes=snapshot["estimated_total_minutes"],
        )
        db.add(session)
        db.flush()
        for position_no, position in enumerate(snapshot["positions"], start=1):
            db.add(PlanItem(
                plan_session_id=session.id, position_no=position_no,
                replaces_item_id=request.item_id if target == (sequence, position_no) else None,
                exercise_iri=position["exercise_iri"], display_name=position.get("display_name"),
                slot_focus=position["slot_focus"], prescription=position["prescription"],
                estimated_position_minutes=position["estimated_position_minutes"],
            ))
    db.add(PlanExecutionCheck(
        plan_version_id=version.id, checked_input_versions=inputs.versions.model_dump(mode="json"),
        result=validation.result, reason_codes=validation.reason_codes,
        estimated_session_minutes=validation.estimated_session_minutes,
    ))
    if previous:
        previous.status = "superseded"
    plan.current_version_id = version.id
    request.confirmed_option_id = option.id
    return version


def reject_existing_plan(db, actor):
    if db.scalar(select(Plan.id).where(Plan.client_id == actor, Plan.current_version_id.is_not(None))):
        raise ApiError(409, "PLAN_ALREADY_EXISTS", "У вас уже есть текущий план")


def check_publication_base(db, actor, request):
    if request.mode == "new_plan":
        reject_existing_plan(db, actor)
        return
    if request.mode == "adjust_load":
        confirm_adjustment_basis(
            db, actor, request.base_plan_version_id, request.workout_id,
            request.load_adjustment_snapshot["policy_version"],
        )
        return
    if request.mode == "soft_return":
        confirm_soft_return_basis(db, actor, request.base_plan_version_id)
        return
    current = db.scalar(select(Plan.current_version_id).where(Plan.client_id == actor))
    if current != request.base_plan_version_id or current is None:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")


@router.post("/{request_id}/confirm", status_code=201)
def confirm_plan(
    request_id: UUID, payload: ConfirmRequest, response: Response, db: DB, actor: Actor,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
) -> PublicationResult:
    operation_payload = {"request_id": request_id, "option_id": payload.option_id}
    if payload.base_plan_version_id is not None:
        operation_payload["base_plan_version_id"] = payload.base_plan_version_id
    payload_hash = fingerprint(operation_payload)
    lock_client(db, actor)
    request, option, accepted = confirmation(
        db, actor, request_id, payload.option_id, key, payload_hash, payload.base_plan_version_id,
    )
    if accepted:
        record_operation(db, actor, key, payload_hash, accepted.plan_version_id)
        db.commit()
        response.status_code = 200
        return accepted

    check_publication_base(db, actor, request)
    adjusting_load = request.mode == "adjust_load"
    soft_returning = request.mode == "soft_return"
    versions = request.input_versions.copy()
    sessions = [PlanSession.model_validate(item) for item in option.snapshot]
    db.rollback()
    validation_error = None
    try:
        inputs = load_validation_inputs(actor, sessions)
        if inputs.versions.model_dump(mode="json") != versions:
            raise ApiError(409, "STALE_OPTIONS", "Условия подбора изменились. Пересчитайте варианты")
        if adjusting_load:
            check_adjustment_inputs(inputs)
        elif soft_returning:
            require_current_context(inputs)
    except ApiError as error:
        if error.payload["error"]["code"] == "PROFILE_INCOMPLETE":
            validation_error = ApiError(409, "STALE_OPTIONS", "Анкета изменилась. Пересчитайте варианты")
        else:
            validation_error = error

    # A concurrent accepted choice takes precedence over a delayed external failure.
    lock_client(db, actor)
    request, option, accepted = confirmation(
        db, actor, request_id, payload.option_id, key, payload_hash, payload.base_plan_version_id,
    )
    if accepted:
        record_operation(db, actor, key, payload_hash, accepted.plan_version_id)
        db.commit()
        response.status_code = 200
        return accepted
    check_publication_base(db, actor, request)
    if validation_error:
        raise validation_error
    validation = validate_with_review(db, inputs, sessions)
    if validation.result != "passed":
        raise ApiError(409, "OPTION_NOT_ELIGIBLE", "Вариант не прошёл итоговую проверку")
    version = persist_version(db, actor, request, option, inputs, validation)
    record_operation(db, actor, key, payload_hash, version.id)
    result = published_result(db, version)
    db.commit()
    return result
