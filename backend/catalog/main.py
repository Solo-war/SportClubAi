import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, Response

from backend.common import ApiError, application, internal
from backend.plan_contract import Candidate, CatalogEvaluation, EvaluateCandidatesRequest, SYNTHETIC_CATALOG_SOURCE

app = application()
FIXTURES = Path(__file__).parents[1] / "demo" / "fixtures.json"
DEFAULT_OWL_PATH = (
    Path(__file__).parents[2] / "AI_Trainer_Implementation_Context_Consolidated" / "ontology" / "sports_club_ai_v2_2.owl"
)
DEFAULT_SUPPLEMENT_PATH = Path(__file__).parent / "data" / "supplement.json"
EDUCATIONAL_SUPPLEMENT_PATH = Path(__file__).parents[1] / "demo" / "owl" / "supplement.json"


@asynccontextmanager
async def catalog_lifespan(application):
    application.state.ontology = None
    application.state.ontology_error = None
    application.state.supplement = None
    application.state.supplement_error = None
    application.state.educational_profile = False
    if os.environ.get("PLAN_CATALOG_SOURCE") != "synthetic":
        from backend.catalog.ontology import CatalogLoadError, load_snapshot
        from backend.catalog.supplement import SupplementError, load_supplement

        owl_path = Path(os.environ.get("OWL_PATH", DEFAULT_OWL_PATH))
        supplement_path = Path(os.environ.get("CATALOG_SUPPLEMENT_PATH", DEFAULT_SUPPLEMENT_PATH))
        try:
            educational = os.environ.get("OWL_EDUCATIONAL_PROFILE") == "1"
            if educational != (supplement_path.resolve() == EDUCATIONAL_SUPPLEMENT_PATH.resolve()):
                raise SupplementError("Educational profile and supplement path must match")
            application.state.educational_profile = educational
            application.state.ontology = load_snapshot(owl_path)
            application.state.supplement = load_supplement(supplement_path, application.state.ontology, educational=educational)
        except CatalogLoadError as error:
            application.state.ontology_error = error
        except SupplementError as error:
            application.state.supplement_error = error
    yield


app.router.lifespan_context = catalog_lifespan


def demo_data():
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


@app.get("/health/ready")
def ready(response: Response):
    if os.environ.get("PLAN_CATALOG_SOURCE") == "synthetic":
        if os.environ.get("OWL_EDUCATIONAL_PROFILE") == "1":
            response.status_code = 503
            return {"status": "not_ready", "reason": "MIXED_DATASET_SOURCES"}
        return {"status": "ready", "source": "synthetic"}
    ontology = getattr(app.state, "ontology", None)
    supplement = getattr(app.state, "supplement", None)
    if getattr(app.state, "supplement_error", None) is not None:
        response.status_code = 503
        return {"status": "not_ready", "reason": "SUPPLEMENT_UNAVAILABLE"}
    if ontology is None or getattr(app.state, "ontology_error", None) is not None:
        response.status_code = 503
        return {"status": "not_ready", "reason": "ONTOLOGY_UNAVAILABLE"}
    if supplement is None:
        response.status_code = 503
        return {"status": "not_ready", "reason": "SUPPLEMENT_UNAVAILABLE"}
    from backend.catalog.supplement import catalog_version

    return {
        "status": "ready",
        "ontology_version": ontology.ontology_version,
        "catalog_version": catalog_version(ontology, supplement),
    }


@app.get("/internal/v1/catalog/form-references", dependencies=[Depends(internal)])
def form_references():
    if os.environ.get("PLAN_CATALOG_SOURCE") == "synthetic":
        if os.environ.get("OWL_EDUCATIONAL_PROFILE") == "1":
            raise ApiError(503, "CATALOG_UNAVAILABLE", "Несовместимые источники каталога")
        catalog = demo_data()["synthetic_catalog"]
        references = catalog["form_references"]
        limitation_labels = {
            "http://www.example.org/sports-club-ai#KneeInjury": "Травма колена",
            "http://www.example.org/sports-club-ai#Hypertension": "Гипертония",
            "http://www.example.org/sports-club-ai#BackPain": "Боль в спине",
        }
        equipment_labels = {"synthetic_mat": "Учебный коврик", "synthetic_band": "Учебная лента"}
        return {
            "catalog_version": catalog["catalog_version"],
            "exercise_iris": [entry["exercise_iri"] for entry in catalog["entries"]],
            "limitation_iris": references["limitation_iris"],
            "equipment_ids": references["equipment_ids"],
            "limitations": [{"id": iri, "label": limitation_labels.get(iri, iri)}
                            for iri in references["limitation_iris"]],
            "equipment": [{"id": item, "label": equipment_labels.get(item, item)} for item in references["equipment_ids"]],
        }
    ontology, supplement = _loaded_catalog()
    from backend.catalog.supplement import form_references as build_form_references

    result = build_form_references(ontology, supplement)
    if getattr(app.state, "educational_profile", False):
        result["dataset_origin"] = "educational_fixture"
    return result


@app.post("/internal/v1/catalog/evaluate-candidates", dependencies=[Depends(internal)])
def evaluate_candidates(request: EvaluateCandidatesRequest) -> CatalogEvaluation:
    if os.environ.get("PLAN_CATALOG_SOURCE") == "synthetic":
        if os.environ.get("OWL_EDUCATIONAL_PROFILE") == "1":
            raise ApiError(503, "CATALOG_UNAVAILABLE", "Несовместимые источники каталога")
        catalog = demo_data()["synthetic_catalog"]
        entries = {item["exercise_iri"]: item for item in catalog["entries"]}
        requested = list(dict.fromkeys(request.exercise_iris))
        return CatalogEvaluation(
            catalog_version=catalog["catalog_version"],
            source=SYNTHETIC_CATALOG_SOURCE,
            candidates=[Candidate.model_validate(entries[iri]) for iri in requested if iri in entries],
            unknown_iris=[iri for iri in requested if iri not in entries],
        )
    ontology, supplement = _loaded_catalog()
    from backend.catalog.supplement import SupplementError, evaluate

    try:
        return evaluate(request, ontology, supplement)
    except SupplementError as error:
        raise ApiError(422, "UNKNOWN_LIMITATION_IRI", "Запрос содержит неизвестное ограничение") from error


def _loaded_catalog():
    ontology = getattr(app.state, "ontology", None)
    supplement = getattr(app.state, "supplement", None)
    if (ontology is None or supplement is None or getattr(app.state, "ontology_error", None) is not None
            or getattr(app.state, "supplement_error", None) is not None):
        raise ApiError(503, "CATALOG_UNAVAILABLE", "Каталог временно недоступен")
    return ontology, supplement
