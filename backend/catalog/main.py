import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, Response

from backend.common import ApiError, application, internal
from backend.plan_contract import Candidate, CatalogEvaluation, EvaluateCandidatesRequest

app = application()
FIXTURES = Path(__file__).parents[1] / "demo" / "fixtures.json"
DEFAULT_OWL_PATH = (
    Path(__file__).parents[2] / "AI_Trainer_Implementation_Context_Consolidated" / "ontology" / "sports_club_ai_v2_2.owl"
)
REAL_CATALOG_AVAILABLE = False


@asynccontextmanager
async def catalog_lifespan(application):
    application.state.ontology = None
    application.state.ontology_error = None
    if os.environ.get("PLAN_CATALOG_SOURCE") != "synthetic":
        from backend.catalog.ontology import CatalogLoadError, load_snapshot

        owl_path = Path(os.environ.get("OWL_PATH", DEFAULT_OWL_PATH))
        try:
            application.state.ontology = load_snapshot(owl_path)
        except CatalogLoadError as error:
            application.state.ontology_error = error
    yield


app.router.lifespan_context = catalog_lifespan


def demo_data():
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


@app.get("/health/ready")
def ready(response: Response):
    if os.environ.get("PLAN_CATALOG_SOURCE") == "synthetic":
        return {"status": "ready", "source": "synthetic"}
    ontology = getattr(app.state, "ontology", None)
    if ontology is None or getattr(app.state, "ontology_error", None) is not None or not REAL_CATALOG_AVAILABLE:
        response.status_code = 503
        return {"status": "not_ready", "reason": "ONTOLOGY_UNAVAILABLE"}
    return {"status": "ready", "ontology_version": ontology.ontology_version}


@app.get("/internal/v1/catalog/form-references", dependencies=[Depends(internal)])
def form_references():
    catalog = demo_data()["synthetic_catalog"]
    references = catalog["form_references"]
    limitation_labels = {"http://www.example.org/sports-club-ai#KneeInjury": "Травма колена"}
    return {
        "catalog_version": catalog["catalog_version"],
        "limitation_iris": references["limitation_iris"],
        "equipment_ids": references["equipment_ids"],
        "limitations": [{"id": iri, "label": limitation_labels.get(iri, iri)}
                        for iri in references["limitation_iris"]],
        "equipment": [{"id": item, "label": item} for item in references["equipment_ids"]],
    }


@app.post("/internal/v1/catalog/evaluate-candidates", dependencies=[Depends(internal)])
def evaluate_candidates(request: EvaluateCandidatesRequest) -> CatalogEvaluation:
    if os.environ.get("PLAN_CATALOG_SOURCE") != "synthetic":
        raise ApiError(503, "CATALOG_UNAVAILABLE", "Источник данных подбора временно недоступен")
    catalog = demo_data()["synthetic_catalog"]
    entries = {item["exercise_iri"]: item for item in catalog["entries"]}
    requested = list(dict.fromkeys(request.exercise_iris))
    return CatalogEvaluation(
        catalog_version=catalog["catalog_version"],
        source=catalog["source"],
        candidates=[Candidate.model_validate(entries[iri]) for iri in requested if iri in entries],
        unknown_iris=[iri for iri in requested if iri not in entries],
    )
