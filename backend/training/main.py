import asyncio
import os
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.catalog.client import references
from backend.common import ApiError, application, internal
from backend.plan_contract import SYNTHETIC_CATALOG_SOURCE
from backend.training.clients import check_session
from backend.training.db import database
from backend.training.imported_activity import router as imported_activity_router
from backend.training.ml_features import HistoryFeaturesRequest, HistoryFeaturesResponse, get_history_features
from backend.training.models import Plan, PlanVersion
from backend.training.outbox_relay import run_outbox_relay
from backend.training.plan_requests import router
from backend.training.publication import router as publication_router
from backend.training.current_plan import router as current_router
from backend.training.staff_reviews import router as staff_router
from backend.training.templates import (
    TemplateLoadError, load_templates, runtime_templates, template_exercise_iris,
)
from backend.training.visits import router as visits_router
from backend.training.workouts import router as workouts_router


class ActivePlanSummary(BaseModel):
    has_current_plan: bool
    plan_version_id: UUID | None = None


@asynccontextmanager
async def training_lifespan(application):
    application.state.templates = None
    application.state.template_error = None
    synthetic = os.environ.get("PLAN_CATALOG_SOURCE") == SYNTHETIC_CATALOG_SOURCE
    application.state.plan_catalog_source = SYNTHETIC_CATALOG_SOURCE if synthetic else "owl"
    try:
        if synthetic:
            application.state.templates = load_templates()
        else:
            template_iris = template_exercise_iris()
            allowed_iris = set(references()["exercise_iris"]) if template_iris else set()
            application.state.templates = load_templates(exercise_iris=allowed_iris)
    except (TemplateLoadError, ApiError) as error:
        application.state.template_error = error
    stop_event = asyncio.Event()
    relay_task: asyncio.Task | None = None
    if os.environ.get("ENGAGEMENT_URL", "").strip():
        interval = float(os.environ.get("ENGAGEMENT_RELAY_INTERVAL_SECONDS") or 2)
        relay_task = asyncio.create_task(run_outbox_relay(stop_event, interval))
    try:
        yield
    finally:
        stop_event.set()
        if relay_task is not None:
            relay_task.cancel()
            try:
                await relay_task
            except asyncio.CancelledError:
                pass


app = application()
app.router.lifespan_context = training_lifespan

app.include_router(router)
app.include_router(publication_router)
app.include_router(current_router)
app.include_router(staff_router)
app.include_router(workouts_router)
app.include_router(imported_activity_router)
app.include_router(visits_router)


@app.get("/internal/v1/training/plan-source", dependencies=[Depends(internal)])
def plan_source(request: Request):
    runtime_templates(request.app)
    return {"source": request.app.state.plan_catalog_source}


@app.get("/api/v1/plans/form-options")
def form_options(request: Request):
    check_session(request)
    catalog = references()
    templates = runtime_templates(request.app)
    pairs = sorted({(row.goal_code, row.sessions_per_week) for row in templates.entries})
    return {
        "form_options_version": f"{templates.template_version}:{catalog['catalog_version']}",
        "supported_goal_frequency_pairs": [
            {"goal_code": goal, "sessions_per_week": frequency} for goal, frequency in pairs
        ],
        "equipment": catalog["equipment"],
        "limitations": catalog["limitations"],
    }


@app.get("/internal/v1/clients/{client_id}/active-plan-summary", dependencies=[Depends(internal)])
def active_plan_summary(client_id: UUID, db: Annotated[Session, Depends(database)]) -> ActivePlanSummary:
    """Return whether the client currently has an active or paused plan version."""
    version_id = db.scalar(
        select(PlanVersion.id)
        .join(Plan, Plan.current_version_id == PlanVersion.id)
        .where(
            Plan.client_id == client_id,
            PlanVersion.status.in_(("active", "paused")),
        )
    )
    return ActivePlanSummary(
        has_current_plan=version_id is not None,
        plan_version_id=version_id,
    )


@app.post("/internal/v1/ml/history-features", dependencies=[Depends(internal)])
def history_features(
    payload: HistoryFeaturesRequest, db: Annotated[Session, Depends(database)],
) -> HistoryFeaturesResponse:
    return HistoryFeaturesResponse(
        as_of=payload.as_of,
        items=get_history_features(db, payload.client_ids, payload.as_of),
    )
