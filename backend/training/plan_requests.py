import hashlib
import json
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.catalog.client import evaluate_candidates
from backend.common import ApiError
from backend.plan_contract import InputVersions, PlanRequestResult, TemplateCatalog
from backend.training.calculation import calculate_plan, matching_templates
from backend.training.clients import check_session, fetch_plan_context
from backend.training.db import database
from backend.training.models import OperationKey, PlanOption, PlanRequest, ReviewRequest, PlanVersion
from backend.training.locking import lock_client
from backend.training.templates import load_templates, runtime_templates

router = APIRouter(prefix="/api/v1/plans/requests")
DB = Annotated[Session, Depends(database)]
Actor = Annotated[UUID, Depends(check_session)]
SCOPE = "generate"
POLICY_VERSION = "plan-mvp-1"


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str
    base_plan_version_id: UUID | None = None
    item_id: UUID | None = None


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
    reason_code = next(iter(review.reason_codes), None) if review else None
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
        input_versions=request.input_versions, diagnostics=request.diagnostics,
        options=[
            {"option_id": option.id, "template_key": option.template_key, "template_level": option.template_level,
             "sessions": option.snapshot, "explanation": option.explanation}
            for option in options
        ],
        review={"review_request_id": review.id, "status": review.status, "reason_code": reason_code} if review else None,
    )


def replay(db, actor, key, payload_hash):
    saved = db.get(OperationKey, (actor, SCOPE, key))
    if saved is None:
        return None
    if saved.payload_fingerprint != payload_hash:
        raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "Ключ уже использован для другого запроса")
    return render(db, owned_request(db, saved.result_id, actor))


def inputs(actor, templates: TemplateCatalog | None = None):
    context = fetch_plan_context(actor)
    if context.readiness != "ready":
        raise ApiError(409, "PROFILE_INCOMPLETE", "Завершите или отмените черновик анкеты")
    templates = templates or load_templates()
    iris = sorted({
        iri for template in matching_templates(context, templates)
        for slot in template.session_template.slots for iri in slot.exercise_pool_iris
    })
    # An empty candidate request still checks availability and returns the catalog version.
    catalog = evaluate_candidates(iris, context.answers.limitation_iris, context.context_version)
    versions = InputVersions(
        context_version=context.context_version, profile_version=context.profile_version,
        catalog_version=catalog.catalog_version, template_version=templates.template_version,
        evaluation_policy_version=POLICY_VERSION,
    )
    return context, templates, catalog, versions


def find_or_create_review(db, request, context, versions, calculation):
    dedupe_key = fingerprint([
        request.client_id, request.mode, context.answers.goal_code, versions.context_version, None,
        versions.catalog_version, versions.template_version, versions.evaluation_policy_version,
    ])
    inserted = db.scalar(
        insert(ReviewRequest).values(
            id=uuid4(), client_id=request.client_id, first_request_id=request.id,
            dedupe_key=dedupe_key, status="open", review_revision=1, reason_codes=[calculation.reason_code],
        ).on_conflict_do_nothing(index_elements=[ReviewRequest.dedupe_key]).returning(ReviewRequest.id)
    )
    return inserted or db.scalar(select(ReviewRequest.id).where(ReviewRequest.dedupe_key == dedupe_key))


@router.post("", status_code=201)
def generate(
    payload: GenerateRequest, request: Request, response: Response, db: DB, actor: Actor,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
) -> PlanRequestResult:
    payload_hash = fingerprint(payload.model_dump(mode="json", exclude_unset=True))
    existing = replay(db, actor, key, payload_hash)
    if existing is not None:
        response.status_code = 200
        return existing
    if payload.mode != "new_plan" or {"base_plan_version_id", "item_id"} & payload.model_fields_set:
        raise ApiError(422, "MODE_FIELDS_INVALID", "Поддерживается первичный подбор плана")
    from backend.training.publication import reject_existing_plan

    reject_existing_plan(db, actor)
    db.rollback()
    context, templates, catalog, versions = inputs(actor, runtime_templates(request.app))
    calculated = calculate_plan(context, templates, catalog)

    lock_client(db, actor)
    existing = replay(db, actor, key, payload_hash)
    if existing is not None:
        response.status_code = 200
        return existing

    reject_existing_plan(db, actor)
    request = PlanRequest(
        client_id=actor, initiated_by=actor, mode=payload.mode, input_versions=versions.model_dump(mode="json"),
        result_status=calculated.status, diagnostics=[d.model_dump() for d in calculated.diagnostics],
    )
    db.add(request)
    db.flush()
    if not calculated.options:
        request.review_request_id = find_or_create_review(db, request, context, versions, calculated)
    for rank, option in enumerate(calculated.options, start=1):
        db.add(PlanOption(
            request_id=request.id, rank=rank, template_key=option.template_key, template_level=option.template_level,
            snapshot=[session.model_dump(mode="json") for session in option.sessions],
            explanation=option.explanation.model_dump(mode="json"),
        ))
    db.add(OperationKey(actor_id=actor, operation_scope=SCOPE, key=key,
                        payload_fingerprint=payload_hash, result_id=request.id))
    result = render(db, request)
    db.commit()
    return result


@router.get("/{request_id}")
def get_request(request_id: UUID, db: DB, actor: Actor) -> PlanRequestResult:
    return render(db, owned_request(db, request_id, actor))
