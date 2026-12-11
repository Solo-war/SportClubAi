from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.catalog.client import evaluate_candidates
from backend.common import ApiError
from backend.plan_contract import GenerateRequest, InputVersions, PlanContext, PlanMode, PlanRequestResult, ReviewOutcome
from backend.training.calculation import candidate_diagnostic
from backend.training.clients import (
    StaffIdentity, check_staff_session, fetch_plan_context, require_staff_client, staff_client_ids,
)
from backend.training.db import database
from backend.training.locking import lock_client
from backend.training.models import OperationKey, PlanRequest, ReviewDecision, ReviewRequest
from backend.training.plan_requests import fingerprint, generate_for_client
from backend.training.replacement import require_replacement_base
from backend.training.templates import runtime_templates
from backend.training.validation import POLICY_VERSION


router = APIRouter(prefix="/api/v1/staff/training")
DB = Annotated[Session, Depends(database)]
Staff = Annotated[StaffIdentity, Depends(check_staff_session)]
OperationHeader = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]
Iri = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9+.-]*:[^\s]+$")]
ReviewStatus = Literal["open", "resolved"]
SCOPE = "resolve_review"


class QueueItem(BaseModel):
    review_request_id: UUID
    review_revision: int
    status: ReviewStatus
    client_id: UUID
    first_request_id: UUID
    mode: PlanMode
    base_plan_version_id: UUID | None
    item_id: UUID | None
    reason_codes: list[str]
    candidate_iris: list[str]
    limitation_iris: list[str]


class ReviewPage(BaseModel):
    items: list[QueueItem]
    has_more: bool


class ResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_review_revision: int = Field(gt=0)
    outcome: ReviewOutcome
    note: str = Field(min_length=1)
    exercise_iri: Iri | None = None
    covered_limitation_iris: list[Iri] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_scope(self):
        if not self.note.strip():
            raise ValueError("Укажите основание решения")
        if self.outcome == "candidate_evidence_confirmed":
            if not self.exercise_iri or not self.covered_limitation_iris:
                raise ValueError("Укажите упражнение и покрытые ограничения")
        elif {"exercise_iri", "covered_limitation_iris"} & self.model_fields_set:
            raise ValueError("Покрытие указывается при подтверждении сведений об упражнении")
        return self


class ResolutionResult(BaseModel):
    review_request_id: UUID
    review_revision: int
    status: Literal["resolved"] = "resolved"
    outcome: ReviewOutcome
    recalculation_required: bool


def review_sources(client_ids: list[UUID]):
    return select(ReviewRequest, PlanRequest).join(
        PlanRequest, (PlanRequest.id == ReviewRequest.first_request_id) & (PlanRequest.client_id == ReviewRequest.client_id),
    ).where(ReviewRequest.client_id.in_(client_ids))


def candidate_iris(source: PlanRequest) -> list[str]:
    return sorted({
        diagnostic["exercise_iri"] for diagnostic in source.diagnostics
        if diagnostic["code"] == "LIMITATION_EVIDENCE_MISSING" and diagnostic["status"] == "needs_review"
        and diagnostic["exercise_iri"] is not None
    })


def queue_item(review: ReviewRequest, source: PlanRequest) -> QueueItem:
    snapshot = PlanContext.model_validate(source.context_snapshot) if source.context_snapshot else None
    return QueueItem(
        review_request_id=review.id, review_revision=review.review_revision, status=review.status,
        client_id=review.client_id, first_request_id=review.first_request_id,
        mode=source.mode, base_plan_version_id=source.base_plan_version_id, item_id=source.item_id,
        reason_codes=review.reason_codes, candidate_iris=candidate_iris(source),
        limitation_iris=sorted(set(snapshot.answers.limitation_iris)) if snapshot and snapshot.answers else [],
    )


@router.get("/reviews")
def list_reviews(
    request: Request, db: DB, staff: Staff, status: ReviewStatus = "open",
    limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0)] = 0,
) -> ReviewPage:
    client_ids = staff_client_ids(request)
    if not client_ids:
        return ReviewPage(items=[], has_more=False)
    rows = db.execute(
        review_sources(client_ids).where(ReviewRequest.status == status)
        .order_by(ReviewRequest.created_at, ReviewRequest.id).limit(limit + 1).offset(offset)
    ).all()
    return ReviewPage(items=[queue_item(review, source) for review, source in rows[:limit]], has_more=len(rows) > limit)


def review_not_found():
    return ApiError(404, "NOT_FOUND", "Задача проверки не найдена")


def owned_review(db: Session, review_id: UUID, client_ids: list[UUID]):
    row = db.execute(review_sources(client_ids).where(ReviewRequest.id == review_id)).one_or_none()
    if row is None:
        raise review_not_found()
    return row


def resolution_result(review: ReviewRequest, outcome: ReviewOutcome) -> ResolutionResult:
    return ResolutionResult(
        review_request_id=review.id, review_revision=review.review_revision, outcome=outcome,
        recalculation_required=outcome == "candidate_evidence_confirmed",
    )


def resolution_replay(db: Session, review: ReviewRequest, actor_id: UUID, key: str, payload_hash: str):
    operation = db.get(OperationKey, (actor_id, SCOPE, key))
    if operation is None:
        return None
    if operation.payload_fingerprint != payload_hash:
        raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "Ключ уже использован для другого запроса")
    decision = db.get(ReviewDecision, operation.result_id)
    if decision is None or decision.review_request_id != review.id or decision.reviewer_id != actor_id:
        raise review_not_found()
    return resolution_result(review, decision.outcome)


def require_open_revision(review: ReviewRequest, expected_revision: int):
    if review.review_revision != expected_revision or review.status != "open":
        raise ApiError(409, "REVIEW_REVISION_MISMATCH", "Задача проверки уже изменилась. Перечитайте её")


def stale_review():
    return ApiError(409, "STALE_OPTIONS", "Условия проверки изменились. Пересчитайте варианты")


def verify_evidence(
    request: Request, client_id: UUID, source_snapshot: dict | None, versions: InputVersions,
    reviewed_candidates: list[str], payload: ResolutionRequest,
):
    context = fetch_plan_context(client_id)
    if (
        source_snapshot is None or context.readiness != "ready"
        or context != PlanContext.model_validate(source_snapshot)
        or runtime_templates(request.app).template_version != versions.template_version
        or versions.evaluation_policy_version != POLICY_VERSION
    ):
        raise stale_review()

    iri = payload.exercise_iri
    coverage = set(payload.covered_limitation_iris)
    ineligible = ApiError(409, "OPTION_NOT_ELIGIBLE", "Упражнение или ограничения вне области проверки")
    if iri not in reviewed_candidates or not coverage <= set(context.answers.limitation_iris):
        raise ineligible
    catalog = evaluate_candidates([iri], context.answers.limitation_iris, context.context_version)
    if catalog.catalog_version != versions.catalog_version:
        raise stale_review()
    candidate = next(iter(catalog.candidates), None)
    diagnostic = candidate_diagnostic(context, context.answers.goal_code, candidate, iri)
    if diagnostic is not None and diagnostic.code != "LIMITATION_EVIDENCE_MISSING":
        raise ineligible


@router.post("/reviews/{review_id}/resolve")
def resolve_review(
    review_id: UUID, payload: ResolutionRequest, request: Request, db: DB, staff: Staff, key: OperationHeader,
) -> ResolutionResult:
    accessible_clients = staff_client_ids(request)
    review, source = owned_review(db, review_id, accessible_clients)
    payload_hash = fingerprint({"review_request_id": review_id, "body": payload.model_dump(mode="json", exclude_unset=True)})
    replay = resolution_replay(db, review, staff.actor_id, key, payload_hash)
    if replay is not None:
        return replay
    require_open_revision(review, payload.expected_review_revision)

    client_id = review.client_id
    versions = InputVersions.model_validate(source.input_versions)
    validation_error = None
    if payload.outcome == "candidate_evidence_confirmed":
        source_snapshot = source.context_snapshot
        candidates = candidate_iris(source)
        db.rollback()
        try:
            verify_evidence(request, client_id, source_snapshot, versions, candidates, payload)
        except ApiError as error:
            validation_error = error
        accessible_clients = staff_client_ids(request)

    lock_client(db, client_id)
    # Refresh the row selected before the lock even for changes_required, which skips external checks.
    db.expire_all()
    review, source = owned_review(db, review_id, accessible_clients)
    replay = resolution_replay(db, review, staff.actor_id, key, payload_hash)
    if replay is not None:
        return replay
    require_open_revision(review, payload.expected_review_revision)
    if validation_error:
        raise validation_error
    if payload.outcome == "candidate_evidence_confirmed" and source.mode == "replace_item":
        require_replacement_base(db, client_id, source.base_plan_version_id, source.item_id)

    decision_id = uuid4()
    reserved_id = db.scalar(insert(OperationKey).values(
        actor_id=staff.actor_id, operation_scope=SCOPE, key=key, payload_fingerprint=payload_hash, result_id=decision_id,
    ).on_conflict_do_nothing().returning(OperationKey.result_id))
    if reserved_id is None:
        return resolution_replay(db, review, staff.actor_id, key, payload_hash)

    db.add(ReviewDecision(
        id=decision_id, review_request_id=review.id, reviewer_id=staff.actor_id,
        outcome=payload.outcome, exercise_iri=payload.exercise_iri, coverage=sorted(set(payload.covered_limitation_iris)),
        context_version=versions.context_version, catalog_version=versions.catalog_version, note=payload.note,
    ))
    review.status = "resolved"
    review.review_revision += 1
    review.resolved_at = datetime.now(timezone.utc)
    result = resolution_result(review, payload.outcome)
    db.commit()
    return result


@router.post("/clients/{client_id}/plan-requests", status_code=201)
def generate_for_staff(
    client_id: UUID, payload: GenerateRequest, request: Request, response: Response, db: DB, staff: Staff, key: OperationHeader,
) -> PlanRequestResult:
    require_staff_client(request, client_id)
    result, replayed = generate_for_client(payload, request.app, db, staff.actor_id, client_id, key)
    if replayed:
        response.status_code = 200
    return result
