"""The educational supplement supplies no fabricated review or safety facts."""

from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from backend.catalog.main import app
from backend.catalog.ontology import load_snapshot
from backend.catalog.supplement import SupplementError, catalog_version, evaluate, load_supplement
from backend.catalog.client import _check_origin
from backend.plan_contract import EvaluateCandidatesRequest, PlanContext
from backend.training.calculation import calculate_plan
from backend.training.templates import EDUCATIONAL_TEMPLATE_PATH, TemplateLoadError, load_templates

ROOT = Path(__file__).parents[2]
BASE = "http://www.example.org/sports-club-ai#"
EXERCISES = {BASE + "squats", BASE + "glute_bridge"}


def test_catalog_version_tracks_ontology_and_supplement(tmp_path):
    ontology_path = ROOT / "AI_Trainer_Implementation_Context_Consolidated/ontology/sports_club_ai_v2_2.owl"
    supplement_path = ROOT / "backend/demo/owl/supplement.json"
    ontology = load_snapshot(ontology_path)
    supplement = load_supplement(supplement_path, ontology, educational=True)
    original = catalog_version(ontology, supplement)
    changed_supplement = tmp_path / "supplement.json"
    changed_supplement.write_bytes(supplement_path.read_bytes() + b"\n")
    assert catalog_version(ontology, load_supplement(changed_supplement, ontology, educational=True)) != original
    changed_ontology = tmp_path / "ontology.owl"
    changed_ontology.write_bytes(ontology_path.read_bytes() + b"\n")
    assert catalog_version(load_snapshot(changed_ontology), supplement) != original


def test_educational_fixture_keeps_unknown_facts_unknown():
    ontology = load_snapshot(ROOT / "AI_Trainer_Implementation_Context_Consolidated/ontology/sports_club_ai_v2_2.owl")
    supplement = load_supplement(ROOT / "backend/demo/owl/supplement.json", ontology, educational=True)
    request = EvaluateCandidatesRequest(
        exercise_iris=[BASE + "squats"], limitation_iris=[BASE + "KneeInjury"],
        context_version=UUID(int=1),
    )
    candidate = evaluate(request, ontology, supplement).candidates[0]
    assert candidate.known_contraindication_iris == [BASE + "KneeInjury"]
    assert candidate.required_equipment_ids is None
    assert candidate.evidence.state == "missing"


def test_educational_profile_is_explicit_and_never_uses_production_path(monkeypatch):
    monkeypatch.setenv("OWL_EDUCATIONAL_PROFILE", "1")
    monkeypatch.delenv("CATALOG_SUPPLEMENT_PATH", raising=False)
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 503
    monkeypatch.delenv("TRAINING_TEMPLATE_PATH", raising=False)
    with pytest.raises(TemplateLoadError):
        load_templates(exercise_iris=EXERCISES)


def test_educational_templates_require_profile(monkeypatch):
    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.delenv("OWL_EDUCATIONAL_PROFILE", raising=False)
    monkeypatch.setenv("TRAINING_TEMPLATE_PATH", str(EDUCATIONAL_TEMPLATE_PATH))
    with pytest.raises(TemplateLoadError):
        load_templates(exercise_iris=EXERCISES)
    monkeypatch.setenv("OWL_EDUCATIONAL_PROFILE", "1")
    templates = load_templates(exercise_iris=EXERCISES)
    assert len(templates.entries) == 1


def test_catalog_origin_cannot_be_mixed(monkeypatch):
    monkeypatch.setenv("OWL_EDUCATIONAL_PROFILE", "1")
    _check_origin("educational_fixture")
    with pytest.raises(ValueError):
        _check_origin(None)
    monkeypatch.delenv("OWL_EDUCATIONAL_PROFILE")
    with pytest.raises(ValueError):
        _check_origin("educational_fixture")


def test_synthetic_and_owl_profiles_cannot_be_combined(monkeypatch):
    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    monkeypatch.setenv("OWL_EDUCATIONAL_PROFILE", "1")
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 503
    with pytest.raises(TemplateLoadError):
        load_templates()


def test_educational_catalog_http_marks_origin_and_preserves_owl_fact(monkeypatch):
    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.setenv("OWL_EDUCATIONAL_PROFILE", "1")
    monkeypatch.setenv("CATALOG_SUPPLEMENT_PATH", str(ROOT / "backend/demo/owl/supplement.json"))
    monkeypatch.setenv("SERVICE_KEY", "owl-test-key")
    with TestClient(app) as client:
        response = client.post("/internal/v1/catalog/evaluate-candidates", headers={"X-Service-Key": "owl-test-key"}, json={
            "exercise_iris": [BASE + "squats"], "limitation_iris": [BASE + "KneeInjury"],
            "context_version": str(UUID(int=1)),
        })
    assert response.status_code == 200
    result = response.json()
    assert result["source"] == "owl_v2_2"
    assert result["dataset_origin"] == "educational_fixture"
    assert result["candidates"][0]["known_contraindication_iris"] == [BASE + "KneeInjury"]


def test_educational_catalog_does_not_confirm_absent_evidence(monkeypatch):
    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.setenv("OWL_EDUCATIONAL_PROFILE", "1")
    monkeypatch.setenv("CATALOG_SUPPLEMENT_PATH", str(ROOT / "backend/demo/owl/supplement.json"))
    monkeypatch.setenv("SERVICE_KEY", "owl-test-key")
    with TestClient(app) as client:
        response = client.post("/internal/v1/catalog/evaluate-candidates", headers={"X-Service-Key": "owl-test-key"}, json={
            "exercise_iris": [BASE + "squats"], "limitation_iris": [], "context_version": str(UUID(int=1)),
        })
    assert response.status_code == 200
    assert response.json()["candidates"][0]["evidence"]["state"] == "missing"


def test_training_rejects_contraindication_and_missing_facts(monkeypatch, fixtures):
    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.setenv("OWL_EDUCATIONAL_PROFILE", "1")
    monkeypatch.setenv("TRAINING_TEMPLATE_PATH", str(EDUCATIONAL_TEMPLATE_PATH))
    ontology = load_snapshot(ROOT / "AI_Trainer_Implementation_Context_Consolidated/ontology/sports_club_ai_v2_2.owl")
    supplement = load_supplement(ROOT / "backend/demo/owl/supplement.json", ontology, educational=True)
    templates = load_templates(exercise_iris=EXERCISES)
    answers = fixtures["clients"]["demo_client"]["answers"]
    context = PlanContext(client_id=UUID(int=1), readiness="ready", context_version=UUID(int=2),
        revision_id=UUID(int=3), profile_version=UUID(int=4), profile={"training_level": "beginner"},
        answers=answers)
    catalog = evaluate(EvaluateCandidatesRequest(exercise_iris=sorted(EXERCISES),
        limitation_iris=[], context_version=context.context_version), ontology, supplement)
    result = calculate_plan(context, templates, catalog)
    assert result.status == "review_required"
    assert not result.options
    assert any(d.code == "CATALOG_DATA_INCOMPLETE" for d in result.diagnostics)
    context.answers.limitations_status = "declared"
    context.answers.limitation_iris = [BASE + "KneeInjury"]
    catalog = evaluate(EvaluateCandidatesRequest(exercise_iris=sorted(EXERCISES),
        limitation_iris=context.answers.limitation_iris, context_version=context.context_version), ontology, supplement)
    result = calculate_plan(context, templates, catalog)
    assert not result.options
    assert any(d.code == "KNOWN_CONTRAINDICATION" for d in result.diagnostics)


def test_educational_owl_alternatives_and_conflict():
    ontology = load_snapshot(ROOT / "AI_Trainer_Implementation_Context_Consolidated/ontology/sports_club_ai_v2_2.owl")
    supplement = load_supplement(ROOT / "backend/demo/owl/supplement.json", ontology, educational=True)
    result = evaluate(EvaluateCandidatesRequest(exercise_iris=sorted(EXERCISES), limitation_iris=[BASE + "KneeInjury"], context_version=UUID(int=1)), ontology, supplement)
    candidates = {candidate.exercise_iri: candidate for candidate in result.candidates}
    assert set(supplement.record_by_exercise_iri) == EXERCISES
    assert set(candidates) == EXERCISES
    assert candidates[BASE + "squats"].known_contraindication_iris == [BASE + "KneeInjury"]
    assert candidates[BASE + "glute_bridge"].evidence.state == "missing"


def test_educational_catalog_cannot_be_loaded_as_production(tmp_path):
    ontology = load_snapshot(ROOT / "AI_Trainer_Implementation_Context_Consolidated/ontology/sports_club_ai_v2_2.owl")
    copied = tmp_path / "supplement.json"
    copied.write_bytes((ROOT / "backend/demo/owl/supplement.json").read_bytes())
    with pytest.raises(SupplementError):
        load_supplement(copied, ontology)


def test_catalog_ready_reports_supplement_unavailable_when_profile_mismatches(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.catalog import main as catalog_main

    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.setenv("OWL_EDUCATIONAL_PROFILE", "1")
    monkeypatch.delenv("CATALOG_SUPPLEMENT_PATH", raising=False)
    with TestClient(catalog_main.app) as client:
        resp = client.get("/health/ready")
        assert resp.status_code == 503
        assert resp.json()["reason"] == "SUPPLEMENT_UNAVAILABLE"
