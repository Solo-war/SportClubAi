import json
from pathlib import Path

from backend.plan_contract import PlanRequestResult, TemplateCatalog


def test_generation_contract_examples(fixtures):
    templates = TemplateCatalog.model_validate(fixtures["templates"])
    assert [t.template_key for t in templates.entries] == ["template_short", "template_long"]
    examples = json.loads(Path("tests/fixtures/plan-responses.json").read_text())
    for status, response in examples.items():
        result = PlanRequestResult.model_validate(response)
        assert result.status == status
        assert bool(result.options) == (status == "options_ready")
        assert bool(result.review) == (status != "options_ready")


def test_projection_matches_source_when_present(fixtures):
    path = Path("AI_Trainer_Implementation_Context_Consolidated/docs/project/PLAN_MVP_TEST_FIXTURES.json")
    if path.exists():
        original = json.loads(path.read_text())
        by_id = {row["id"]: row for row in original["scenarios"]}
        assert all(by_id[row["id"]] == row for row in fixtures["scenarios"])
        for key in ("templates", "synthetic_catalog"):
            assert original[key] == fixtures[key]
