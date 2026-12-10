import json
from pathlib import Path

from fastapi import Depends

from backend.common import application, internal

app = application()
FIXTURES = Path(__file__).parents[1] / "demo" / "fixtures.json"


def demo_data():
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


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
