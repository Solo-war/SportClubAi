import os
from contextlib import asynccontextmanager

from fastapi import Request

from backend.catalog.client import references
from backend.common import ApiError, application
from backend.training.clients import check_session
from backend.training.plan_requests import router
from backend.training.publication import router as publication_router
from backend.training.current_plan import router as current_router
from backend.training.staff_reviews import router as staff_router
from backend.training.templates import (
    TemplateLoadError, load_templates, runtime_templates, template_exercise_iris,
)
from backend.training.visits import router as visits_router
from backend.training.workouts import router as workouts_router


@asynccontextmanager
async def training_lifespan(application):
    application.state.templates = None
    application.state.template_error = None
    try:
        if os.environ.get("PLAN_CATALOG_SOURCE") == "synthetic":
            application.state.templates = load_templates()
        else:
            template_iris = template_exercise_iris()
            allowed_iris = set(references()["exercise_iris"]) if template_iris else set()
            application.state.templates = load_templates(exercise_iris=allowed_iris)
    except (TemplateLoadError, ApiError) as error:
        application.state.template_error = error
    yield


app = application()
app.router.lifespan_context = training_lifespan

app.include_router(router)
app.include_router(publication_router)
app.include_router(current_router)
app.include_router(staff_router)
app.include_router(workouts_router)
app.include_router(visits_router)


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
