import json

import pytest


def test_production_templates_are_separate_and_empty_until_approved(monkeypatch):
    from backend.training.templates import load_templates

    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    templates = load_templates()

    assert templates.template_version.startswith("template-catalog-v1-unconfigured:")
    assert templates.entries == []


def test_fixture_templates_require_explicit_synthetic_mode(monkeypatch, fixtures):
    from backend.training.templates import load_templates
    from backend.plan_contract import TemplateCatalog

    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")

    assert load_templates() == TemplateCatalog.model_validate(fixtures["templates"])


def test_unknown_production_template_exercise_iris_are_rejected(monkeypatch, tmp_path, fixtures):
    from backend.training.templates import TemplateLoadError, load_templates

    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    document = json.loads(json.dumps(fixtures["templates"]))
    document["entries"][0]["session_template"]["slots"][0]["exercise_pool_iris"] = ["urn:unknown:exercise"]
    path = tmp_path / "templates.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(TemplateLoadError, match="unknown exercise IRI"):
        load_templates(path=path, exercise_iris={"http://www.example.org/sports-club-ai#squats"})
