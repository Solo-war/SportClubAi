from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.catalog.client import references
from backend.clients.auth import Client, require_client
from backend.clients.db import database
from backend.clients.input_provenance import record_client_limitation_declaration
from backend.clients.questionnaire_models import Context, Profile, Revision
from backend.common import ApiError, internal

router = APIRouter()
PATH = "/api/v1/clients/me/questionnaire"
DB = Annotated[Session, Depends(database)]
ClientID = Annotated[UUID, Depends(require_client)]
Minutes = Annotated[int, Field(ge=10, le=120)]
Day = Annotated[int, Field(ge=1, le=7)]
Experience = Literal["beginner", "intermediate", "experienced"]
LEVELS = {"beginner": "Начальный", "intermediate": "Средний", "experienced": "Продвинутый"}
KNOWN_GOALS = {"lower_body_strength", "cardio_endurance"}


class DraftAnswers(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    goal_code: str | None = None
    experience_level: Experience | None = None
    sessions_per_week: Annotated[int, Field(ge=1, le=3)] | None = None
    available_weekdays: list[Day] | None = None
    max_session_minutes: Minutes | None = None
    preferred_session_minutes: Minutes | None = None
    available_equipment_ids: list[str] | None = None
    limitations_status: Literal["unknown", "none_confirmed", "declared"] | None = None
    limitation_iris: list[str] | None = None


class CompleteAnswers(DraftAnswers):
    goal_code: str
    experience_level: Experience
    sessions_per_week: Annotated[int, Field(ge=1, le=3)]
    available_weekdays: list[Day]
    max_session_minutes: Minutes
    available_equipment_ids: list[str]
    limitations_status: Literal["unknown", "none_confirmed", "declared"]
    limitation_iris: list[str]


class ExpectedRevision(BaseModel):
    expected_revision_id: UUID | None


class SaveRequest(ExpectedRevision):
    save_as: Literal["draft", "complete"]
    answers: dict


def invalid(fields, code="INVALID_INPUT"):
    return ApiError(422, code, "Проверьте ответы анкеты", fields)


def validate_answers(raw, complete):
    model = CompleteAnswers if complete else DraftAnswers
    try:
        answers = model.model_validate(raw)
    except ValidationError as error:
        raise invalid([
            {"field": str(item["loc"][0]), "code": item["type"].upper()}
            for item in error.errors()
        ]) from error
    if not complete:
        return answers.model_dump(exclude_unset=True)

    fields = []

    def reject(field, code):
        fields.append({"field": field, "code": code})

    if answers.goal_code not in KNOWN_GOALS:
        reject("goal_code", "UNKNOWN_GOAL")
    days = answers.available_weekdays
    if len(set(days)) != len(days) or len(days) < answers.sessions_per_week:
        reject("available_weekdays", "INVALID_SCHEDULE")
    preferred = answers.preferred_session_minutes
    if preferred is not None and preferred > answers.max_session_minutes:
        reject("preferred_session_minutes", "ABOVE_MAXIMUM")
    limitations = answers.limitation_iris
    if answers.limitations_status == "unknown":
        reject("limitations_status", "REQUIRED")
    if answers.limitations_status == "declared" and not limitations:
        reject("limitation_iris", "REQUIRED_FOR_DECLARED")
    if answers.limitations_status == "none_confirmed" and limitations:
        reject("limitation_iris", "MUST_BE_EMPTY")
    if len(set(limitations)) != len(limitations):
        reject("limitation_iris", "DUPLICATE")
    if len(set(answers.available_equipment_ids)) != len(answers.available_equipment_ids):
        reject("available_equipment_ids", "DUPLICATE")
    if fields:
        raise invalid(fields)

    catalog = references()
    if set(limitations) - set(catalog["limitation_iris"]):
        raise invalid([{"field": "limitation_iris", "code": "UNKNOWN_LIMITATION_IRI"}], "UNKNOWN_LIMITATION_IRI")
    if set(answers.available_equipment_ids) - set(catalog["equipment_ids"]):
        raise invalid([{"field": "available_equipment_ids", "code": "UNKNOWN_EQUIPMENT"}])
    return answers.model_dump()


def selected_revision(context):
    return (context.draft_revision_id or context.completed_revision_id) if context else None


def state(db, context):
    revision_id = selected_revision(context)
    revision = db.get(Revision, revision_id) if revision_id else None
    profile = db.get(Profile, context.profile_id) if context and context.profile_id else None
    completed = db.get(Revision, context.completed_revision_id) if profile else None
    status = "missing"
    if context and context.draft_revision_id:
        status = "draft"
    elif context and context.completed_revision_id:
        status = "completed"
    return {
        "status": status,
        "revision_id": revision_id,
        "answers": revision.answers if revision else None,
        "profile_version": profile.id if profile else None,
        "context_version": context.context_version if context else None,
        "readiness": "ready" if status == "completed" else "incomplete",
        "profile": {
            "training_level": profile.training_level,
            "profile_rule_version": profile.profile_rule_version,
            "explanation": profile.explanation,
            "answers": completed.answers,
        } if profile else None,
    }


def locked_context(db, client_id, expected):
    # The account row exists even before the first questionnaire save.
    db.execute(select(Client.id).where(Client.id == client_id).with_for_update()).scalar_one()
    context = db.get(Context, client_id)
    if selected_revision(context) != expected:
        raise ApiError(409, "QUESTIONNAIRE_REVISION_MISMATCH", "Анкета изменилась. Перечитайте текущую версию")
    return context


@router.get(PATH)
def get_questionnaire(db: DB, client_id: ClientID):
    return state(db, db.get(Context, client_id))


@router.put(PATH)
def save_questionnaire(payload: SaveRequest, db: DB, client_id: ClientID):
    complete = payload.save_as == "complete"
    answers = validate_answers(payload.answers, complete)
    context = locked_context(db, client_id, payload.expected_revision_id)
    if context is None:
        context = Context(client_id=client_id)
        db.add(context)

    last_number = db.scalar(select(func.max(Revision.revision_no)).where(Revision.client_id == client_id))
    revision = Revision(
        client_id=client_id, revision_no=(last_number or 0) + 1,
        state="completed" if complete else "draft",
        previous_revision_id=selected_revision(context), answers=answers,
        completed_at=datetime.now(timezone.utc) if complete else None,
    )
    db.add(revision)
    db.flush()
    record_client_limitation_declaration(db, client_id, revision)
    if complete:
        level = answers["experience_level"]
        profile = Profile(
            client_id=client_id, questionnaire_revision_id=revision.id,
            profile_rule_version="profile-mvp-1", training_level=level,
            explanation=f"Уровень «{LEVELS[level]}» выбран по вашему ответу о тренировочном опыте.",
        )
        db.add(profile)
        db.flush()
        context.profile_id = profile.id
        context.completed_revision_id = revision.id
        context.draft_revision_id = None
    else:
        context.draft_revision_id = revision.id
    context.context_version = uuid4()
    result = state(db, context)
    db.commit()
    return result


@router.post(PATH + "/discard-draft")
def discard_draft(payload: ExpectedRevision, db: DB, client_id: ClientID):
    context = locked_context(db, client_id, payload.expected_revision_id)
    if context is None or context.draft_revision_id is None:
        raise ApiError(409, "QUESTIONNAIRE_REVISION_MISMATCH", "Нет текущего черновика")
    draft = db.get(Revision, context.draft_revision_id)
    draft.state = "discarded"
    context.draft_revision_id = None
    context.context_version = uuid4()
    result = state(db, context)
    db.commit()
    return result


@router.get("/internal/v1/clients/{client_id}/plan-context", dependencies=[Depends(internal)])
def plan_context(client_id: UUID, db: DB):
    if db.get(Client, client_id) is None:
        raise ApiError(404, "NOT_FOUND", "Клиент не найден")
    context = db.get(Context, client_id)
    result = state(db, context)
    ready = result["readiness"] == "ready"
    return {
        "client_id": client_id,
        "readiness": result["readiness"],
        "context_version": result["context_version"],
        "revision_id": result["revision_id"] if ready else None,
        "answers": result["answers"] if ready else None,
        "profile_version": result["profile_version"],
        "profile": result["profile"],
    }
