import json
from copy import deepcopy
from pathlib import Path

from backend.plan_contract import PlanRequestResult, TemplateCatalog


def test_generation_contract_examples(fixtures):
    templates = TemplateCatalog.model_validate(fixtures["templates"])
    assert {t.template_key for t in templates.entries} == {"template_short", "template_long", "template_cardio"}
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
        # S18 and the catalogs deliberately extend the archived MVP with
        # replacement candidates and a second educational goal.
        assert all(by_id[row["id"]] == row for row in fixtures["scenarios"] if row["id"] != "S18")
        assert {row["id"] for row in fixtures["scenarios"]} <= by_id.keys()
        expected_s18 = deepcopy(by_id["S18"])
        expected_s18["expected"]["supported_goal_frequency_pairs"].insert(
            0, {"goal_code": "cardio_endurance", "sessions_per_week": 2}
        )
        assert next(row for row in fixtures["scenarios"] if row["id"] == "S18") == expected_s18
        old_templates = {row["template_key"]: row for row in original["templates"]["entries"]}
        new_templates = {row["template_key"]: row for row in fixtures["templates"]["entries"]}
        for key, old in old_templates.items():
            assert new_templates[key]["goal_code"] == old["goal_code"]
            assert new_templates[key]["sessions_per_week"] == old["sessions_per_week"]
