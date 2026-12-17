import hashlib
import json
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, Header, Request, Response
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.catalog.client import evaluate_candidates
from backend.common import ApiError
from backend.plan_contract import GenerateRequest, InputVersions, PlanRequestResult, TemplateCatalog
from backend.training.calculation import calculate_plan, matching_templates
from backend.training.clients import check_session, fetch_plan_context
from backend.training.db import database
from backend.training.load_adjustment import (
    calculate_adjustment, check_adjustment_inputs, require_adjustment_basis, require_demo_policy,
)
from backend.training.locking import lock_client
from backend.training.models import OperationKey, PlanOption, PlanRequest, PlanVersion, ReviewDecision, ReviewRequest
from backend.training.replacement import (
    calculate_replacement, load_replacement_base, replacement_pool, require_replacement_base,
)
from backend.training.review_evidence import apply_review_evidence
from backend.training.soft_return import calculate_soft_return, require_soft_return_base
from backend.training.templates import load_templates, runtime_templates
from backend.training.validation import POLICY_VERSION, load_validation_inputs, require_current_context

router = APIRouter(prefix="/api/v1/plans/requests")
DB = Annotated[Session, Depends(database)]
Actor = Annotated[UUID, Depends(check_session)]
SCOPE = "generate"


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def owned_request(db, request_id, actor):
    result = db.scalar(select(PlanRequest).where(PlanRequest.id == request_id, PlanRequest.client_id == actor))
    if result is None:
        raise ApiError(404, "NOT_FOUND", "Расчёт не найден")
    return result


def render(db, request):
    options = db.scalars(select(PlanOption).where(PlanOption.request_id == request.id).order_by(PlanOption.rank))
    review = db.get(ReviewRequest, request.review_request_id) if request.review_request_id else None
    public_review = None
    if review:
        public_review = {
            "review_request_id": review.id, "status": review.status, "reason_code": review.reason_codes[0],
        }
        if review.status == "resolved":
            public_review["outcome"] = db.scalar(
                select(ReviewDecision.outcome).where(ReviewDecision.review_request_id == review.id)
            )
    confirmation = None
    if request.confirmed_option_id:
        version = db.scalar(select(PlanVersion).where(PlanVersion.source_option_id == request.confirmed_option_id))
        confirmation = {
            "option_id": request.confirmed_option_id, "plan_id": version.plan_id,
            "plan_version_id": version.id, "version_status": version.status,
        }
    return PlanRequestResult(
        confirmation=confirmation,
        request_id=request.id, mode=request.mode, status=request.result_status,
        base_plan_version_id=request.base_plan_version_id, item_id=request.item_id,
        input_versions=request.input_versions, diagnostics=request.diagnostics,
        load_adjustment=request.load_adjustment_snapshot,
        soft_return=request.soft_return_snapshot,
        options=[
            {"option_id": option.id, "template_key": option.template_key, "template_level": option.template_level,
             "sessions": option.snapshot, "explanation": option.explanation}
            for option in options
        ],
        review=public_review,
    )


def replay(db, actor, client_id, key, payload_hash):
    saved = db.get(OperationKey, (actor, SCOPE, key))
    if saved is None:
        return None
    if saved.payload_fingerprint != payload_hash:
        raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "Ключ уже использован для другого запроса")
    return render(db, owned_request(db, saved.result_id, client_id))


def inputs(client_id, templates: TemplateCatalog | None = None, base=None):
    context = fetch_plan_context(client_id)
    if context.readiness != "ready":
        raise ApiError(409, "PROFILE_INCOMPLETE", "Завершите или отмените черновик анкеты")
    templates = templates or load_templates()
    if base is None:
        iris = {
            iri for template in matching_templates(context, templates)
            for slot in template.session_template.slots for iri in slot.exercise_pool_iris
        }
    else:
        sessions, session_index, position_index = base
        pool = replacement_pool(context, templates, sessions[session_index].positions[position_index])
        iris = set(pool) | {position.exercise_iri for session in sessions for position in session.positions}
    # An empty candidate request still checks availability and returns the catalog version.
    catalog = evaluate_candidates(sorted(iris), context.answers.limitation_iris, context.context_version)
    versions = InputVersions(
        context_version=context.context_version, profile_version=context.profile_version,
        catalog_version=catalog.catalog_version, template_version=templates.template_version,
        evaluation_policy_version=POLICY_VERSION,
        dataset_origin=catalog.dataset_origin,
    )
    return context, templates, catalog, versions


def find_or_create_review(db, request, context, versions, calculation):
    dedupe_key = fingerprint([
        request.client_id, request.mode, request.item_id or context.answers.goal_code,
        versions.context_version, request.base_plan_version_id,
        versions.catalog_version, versions.template_version, versions.evaluation_policy_version,
    ])
    inserted = db.scalar(
        insert(ReviewRequest).values(
            id=uuid4(), client_id=request.client_id, first_request_id=request.id,
            dedupe_key=dedupe_key, status="open", review_revision=1, reason_codes=[calculation.reason_code],
        ).on_conflict_do_nothing(index_elements=[ReviewRequest.dedupe_key]).returning(ReviewRequest.id)
    )
    if inserted is not None:
        return inserted
    existing = db.scalar(select(ReviewRequest).where(ReviewRequest.dedupe_key == dedupe_key))
    original = db.get(PlanRequest, existing.first_request_id)
    if original.context_snapshot is None and original.input_versions == request.input_versions:
        # Legacy requests have no snapshot. Restore it only from an exact version match.
        original.context_snapshot = request.context_snapshot
    return existing.id


def save_options(db, request_id, options):
    for rank, option in enumerate(options, start=1):
        db.add(PlanOption(
            request_id=request_id, rank=rank, template_key=option.template_key, template_level=option.template_level,
            snapshot=[session.model_dump(mode="json") for session in option.sessions],
            explanation=option.explanation.model_dump(mode="json"),
        ))


def _prepare_revision_inputs(db: Session, actor: UUID, current, check_inputs):
    """Release DB locks, load external context/catalog inputs, and capture any ApiError."""
    db.rollback()
    try:
        validation_inputs = load_validation_inputs(actor, current.sessions)
        check_inputs(validation_inputs)
        return validation_inputs, None
    except ApiError as error:
        return None, error


def _persist_revision_request(
    db: Session, actor: UUID, key: str, payload_hash: str, request: PlanRequest, option,
) -> tuple[PlanRequestResult, bool]:
    db.add(request)
    db.flush()
    db.add(OperationKey(actor_id=actor, operation_scope=SCOPE, key=key,
                        payload_fingerprint=payload_hash, result_id=request.id))
    if option is not None:
        save_options(db, request.id, [option])
    result = render(db, request)
    db.commit()
    return result, False


def generate_adjustment(
    payload: GenerateRequest, db: Session, actor: UUID, key: str, payload_hash: str,
) -> tuple[PlanRequestResult, bool]:
    from backend.training.current_plan import snapshot

    lock_client(db, actor)
    existing = replay(db, actor, actor, key, payload_hash)
    if existing is not None:
        return existing, True
    policy = require_demo_policy()
    version_id, workout_id = payload.base_plan_version_id, payload.workout_id
    require_adjustment_basis(db, actor, version_id, workout_id)
    current, _ = snapshot(db, actor)
    if current is None or current.plan_version_id != version_id:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")
    validation_inputs, input_error = _prepare_revision_inputs(db, actor, current, check_adjustment_inputs)

    lock_client(db, actor)
    existing = replay(db, actor, actor, key, payload_hash)
    if existing is not None:
        return existing, True
    version, workout = require_adjustment_basis(db, actor, version_id, workout_id)
    if input_error is not None:
        raise input_error

    status, details, option = calculate_adjustment(db, current, version, workout, validation_inputs, policy)
    request = PlanRequest(
        id=uuid4(), client_id=actor, initiated_by=actor, mode="adjust_load",
        base_plan_version_id=version_id, workout_id=workout_id, load_adjustment_snapshot=details.model_dump(mode="json"),
        context_snapshot=validation_inputs.context.model_dump(mode="json"),
        input_versions=validation_inputs.versions.model_dump(mode="json"), result_status=status, diagnostics=[],
    )
    return _persist_revision_request(db, actor, key, payload_hash, request, option)


def generate_soft_return(
    payload: GenerateRequest, db: Session, actor: UUID, key: str, payload_hash: str,
) -> tuple[PlanRequestResult, bool]:
    from backend.training.current_plan import snapshot

    lock_client(db, actor)
    existing = replay(db, actor, actor, key, payload_hash)
    if existing is not None:
        return existing, True
    version_id = payload.base_plan_version_id
    require_soft_return_base(db, actor, version_id)
    current, _ = snapshot(db, actor)
    if current is None or current.plan_version_id != version_id:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")
    validation_inputs, input_error = _prepare_revision_inputs(db, actor, current, require_current_context)

    lock_client(db, actor)
    existing = replay(db, actor, actor, key, payload_hash)
    if existing is not None:
        return existing, True
    version = require_soft_return_base(db, actor, version_id)
    if input_error is not None:
        raise input_error

    status, details, option = calculate_soft_return(
        db, current, version, validation_inputs,
        explicit_break_days=payload.break_days, explicit_rpe=payload.rpe,
    )
    request = PlanRequest(
        id=uuid4(), client_id=actor, initiated_by=actor, mode="soft_return",
        base_plan_version_id=version_id,
        soft_return_snapshot=details.model_dump(mode="json"),
        context_snapshot=validation_inputs.context.model_dump(mode="json"),
        input_versions=validation_inputs.versions.model_dump(mode="json"),
        result_status=status, diagnostics=[],
    )
    return _persist_revision_request(db, actor, key, payload_hash, request, option)


def generate_for_client(
    payload: GenerateRequest, application: FastAPI, db: Session, actor_id: UUID, client_id: UUID, key: str,
) -> tuple[PlanRequestResult, bool]:
    from backend.training.publication import reject_existing_plan

    body = payload.model_dump(mode="json", exclude_unset=True)
    payload_hash = fingerprint(body if actor_id == client_id else {"client_id": client_id, "body": body})
    existing = replay(db, actor_id, client_id, key, payload_hash)
    if existing is not None:
        return existing, True

    mode_error = ApiError(422, "MODE_FIELDS_INVALID", "Проверьте режим и исходные данные расчёта")
    if payload.mode == "adjust_load":
        if (actor_id != client_id or payload.base_plan_version_id is None or payload.workout_id is None
                or {"item_id", "break_days", "rpe"} & payload.model_fields_set):
            raise mode_error
        return generate_adjustment(payload, db, client_id, key, payload_hash)
    if payload.mode == "soft_return":
        if (actor_id != client_id or payload.base_plan_version_id is None
                or {"item_id", "workout_id"} & payload.model_fields_set):
            raise mode_error
        return generate_soft_return(payload, db, client_id, key, payload_hash)
    if {"workout_id", "break_days", "rpe"} & payload.model_fields_set:
        raise mode_error
    if payload.mode == "new_plan":
        if {"base_plan_version_id", "item_id"} & payload.model_fields_set:
            raise mode_error
        reject_existing_plan(db, client_id)
        base = None
    elif payload.mode == "replace_item":
        if payload.base_plan_version_id is None or payload.item_id is None:
            raise mode_error
        base = load_replacement_base(db, client_id, payload.base_plan_version_id, payload.item_id)
    else:
        raise mode_error

    db.rollback()
    calculation_error = None
    try:
        context, templates, catalog, versions = inputs(client_id, runtime_templates(application), base)
    except ApiError as error:
        calculation_error = error

    lock_client(db, client_id)
    existing = replay(db, actor_id, client_id, key, payload_hash)
    if existing is not None:
        return existing, True
    if base is None:
        reject_existing_plan(db, client_id)
    else:
        require_replacement_base(db, client_id, payload.base_plan_version_id, payload.item_id)
    if calculation_error is not None:
        raise calculation_error

    catalog = apply_review_evidence(db, context, catalog)
    if base is None:
        calculated = calculate_plan(context, templates, catalog)
    else:
        sessions, session_index, position_index = base
        pool = replacement_pool(context, templates, sessions[session_index].positions[position_index])
        calculated = calculate_replacement(
            context, sessions, session_index, position_index, catalog, candidate_templates=pool,
        )

    request_id = uuid4()
    # A staff key is shared across target clients, which have different client locks.
    reserved_id = db.scalar(insert(OperationKey).values(
        actor_id=actor_id, operation_scope=SCOPE, key=key, payload_fingerprint=payload_hash, result_id=request_id,
    ).on_conflict_do_nothing().returning(OperationKey.result_id))
    if reserved_id is None:
        return replay(db, actor_id, client_id, key, payload_hash), True
    request = PlanRequest(
        id=request_id, client_id=client_id, initiated_by=actor_id, mode=payload.mode,
        base_plan_version_id=payload.base_plan_version_id, item_id=payload.item_id,
        context_snapshot=context.model_dump(mode="json"), input_versions=versions.model_dump(mode="json"),
        result_status=calculated.status, diagnostics=[d.model_dump() for d in calculated.diagnostics],
    )
    db.add(request)
    db.flush()
    if not calculated.options:
        request.review_request_id = find_or_create_review(db, request, context, versions, calculated)
    save_options(db, request.id, calculated.options)
    result = render(db, request)
    db.commit()
    return result, False


@router.post("", status_code=201)
def generate(
    payload: GenerateRequest, request: Request, response: Response, db: DB, actor: Actor,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
) -> PlanRequestResult:
    result, replayed = generate_for_client(payload, request.app, db, actor, actor, key)
    if replayed:
        response.status_code = 200
    return result


@router.get("/{request_id}")
def get_request(request_id: UUID, db: DB, actor: Actor) -> PlanRequestResult:
    return render(db, owned_request(db, request_id, actor))
