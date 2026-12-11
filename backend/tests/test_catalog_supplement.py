import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.catalog.main import app
from backend.catalog.ontology import load_snapshot
from backend.catalog.supplement import SupplementError, evaluate, load_supplement


ROOT = Path(__file__).parents[1]
OWL = ROOT.parent / "AI_Trainer_Implementation_Context_Consolidated" / "ontology" / "sports_club_ai_v2_2.owl"
SUPPLEMENT = ROOT / "catalog" / "data" / "supplement.json"
BASE = "http://www.example.org/sports-club-ai#"


def _request(*iris, limitations=()):
    from backend.plan_contract import EvaluateCandidatesRequest

    return EvaluateCandidatesRequest(
        exercise_iris=list(iris),
        limitation_iris=list(limitations),
        context_version="00000000-0000-0000-0000-000000000001",
    )


def test_catalog_missing_equipment():
    snapshot = load_snapshot(OWL)
    result = evaluate(
        _request(BASE + "squats", limitations=[BASE + "KneeInjury"]),
        snapshot,
        load_supplement(SUPPLEMENT, snapshot),
    )

    candidate = result.candidates[0]
    assert candidate.required_equipment_ids is None
    assert candidate.evidence.state == "missing"
    assert candidate.known_contraindication_iris == [BASE + "KneeInjury"]


def test_none_confirmed_uses_only_ready_context_self_report():
    snapshot = load_snapshot(OWL)
    request = _request(BASE + "squats")
    result = evaluate(request, snapshot, load_supplement(SUPPLEMENT, snapshot))

    assert result.candidates[0].evidence.model_dump() == {
        "state": "confirmed_for_scope",
        "profile_scope": "none_confirmed",
        "covered_limitation_iris": [],
        "context_version": request.context_version,
    }


def test_unknown_iri():
    snapshot = load_snapshot(OWL)
    result = evaluate(_request("urn:unknown:exercise"), snapshot, load_supplement(SUPPLEMENT, snapshot))

    assert result.candidates == []
    assert result.unknown_iris == ["urn:unknown:exercise"]


def test_catalog_version_changes(tmp_path):
    snapshot = load_snapshot(OWL)
    original = load_supplement(SUPPLEMENT, snapshot)
    changed_data = json.loads(SUPPLEMENT.read_text(encoding="utf-8"))
    changed_data["revision"] = "approved-supplement-v2"
    changed_path = tmp_path / "supplement.json"
    changed_path.write_text(json.dumps(changed_data), encoding="utf-8")
    changed = load_supplement(changed_path, snapshot)

    assert evaluate(_request(BASE + "squats"), snapshot, original).catalog_version != evaluate(
        _request(BASE + "squats"), snapshot, changed
    ).catalog_version


def test_catalog_version_changes_with_owl_snapshot_bytes(tmp_path):
    original_snapshot = load_snapshot(OWL)
    original_supplement = load_supplement(SUPPLEMENT, original_snapshot)
    changed_path = tmp_path / "ontology.owl"
    changed_path.write_bytes(OWL.read_bytes() + b"\n<!-- approved ontology revision -->\n")
    changed_snapshot = load_snapshot(changed_path)
    changed_supplement = load_supplement(SUPPLEMENT, changed_snapshot)

    assert evaluate(_request(BASE + "squats"), original_snapshot, original_supplement).catalog_version != evaluate(
        _request(BASE + "squats"), changed_snapshot, changed_supplement
    ).catalog_version


def test_form_references_from_owl(monkeypatch):
    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.setenv("SERVICE_KEY", "catalog-test-key")
    monkeypatch.setenv("OWL_PATH", str(OWL))
    with TestClient(app) as client:
        response = client.get("/internal/v1/catalog/form-references", headers={"X-Service-Key": "catalog-test-key"})

    assert response.status_code == 200
    data = response.json()
    assert set(data["limitation_iris"]) == {
        BASE + "KneeInjury", BASE + "Hypertension", BASE + "BackPain"
    }
    assert data["equipment_ids"] == []
    assert set(data["exercise_iris"]) == set(load_snapshot(OWL).exercise_by_iri)
    assert set(row["id"] for row in data["limitations"]) == set(data["limitation_iris"])


def test_real_evaluation_endpoint_uses_owl_snapshot(monkeypatch):
    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.setenv("SERVICE_KEY", "catalog-test-key")
    monkeypatch.setenv("OWL_PATH", str(OWL))
    request = {
        "exercise_iris": [BASE + "squats", "urn:unknown:exercise"],
        "limitation_iris": [],
        "context_version": "00000000-0000-0000-0000-000000000001",
    }
    with TestClient(app) as client:
        response = client.post(
            "/internal/v1/catalog/evaluate-candidates",
            json=request,
            headers={"X-Service-Key": "catalog-test-key"},
        )

    assert response.status_code == 200
    result = response.json()
    assert result["source"] == "owl_v2_2"
    assert result["candidates"][0]["exercise_focus"]
    assert result["candidates"][0]["estimated_position_minutes"]
    assert result["candidates"][0]["required_equipment_ids"] is None
    assert result["unknown_iris"] == ["urn:unknown:exercise"]


def test_unapproved_research_data_rejected():
    snapshot = load_snapshot(OWL)
    research_file = Path(__file__).parents[2] / "docs" / "ontology" / "external-catalog-candidates.json"

    with pytest.raises(SupplementError):
        load_supplement(research_file, snapshot)
