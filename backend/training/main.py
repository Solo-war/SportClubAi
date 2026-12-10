from fastapi import Request

from backend.catalog.client import references
from backend.catalog.main import demo_data
from backend.common import application
from backend.training.clients import check_session
from backend.training.plan_requests import router

app = application()
from backend.training.publication import router as publication_router

app.include_router(router)
app.include_router(publication_router)


@app.get("/api/v1/plans/form-options")
def form_options(request: Request):
    check_session(request)
    catalog = references()
    templates = demo_data()["templates"]
    pairs = sorted({(row["goal_code"], row["sessions_per_week"]) for row in templates["entries"]})
    return {
        "form_options_version": f"{templates['template_version']}:{catalog['catalog_version']}",
        "supported_goal_frequency_pairs": [
            {"goal_code": goal, "sessions_per_week": frequency} for goal, frequency in pairs
        ],
        "equipment": catalog["equipment"],
        "limitations": catalog["limitations"],
    }

from backend.training.current_plan import router as current_router

app.include_router(current_router)
