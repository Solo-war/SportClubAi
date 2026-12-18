import json
from copy import deepcopy
from pathlib import Path

from backend.plan_contract import PlanRequestResult, TemplateCatalog


def test_generation_contract_examples(fixtures):
    templates = TemplateCatalog.model_validate(fixtures["templates"])
    assert {"template_short", "template_long", "template_cardio"} <= {t.template_key for t in templates.entries}
    assert {(t.goal_code, t.sessions_per_week) for t in templates.entries} == {
        (goal, frequency) for goal in ("lower_body_strength", "cardio_endurance") for frequency in (1, 2, 3)
    }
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
        assert all(by_id[row["id"]] == row for row in fixtures["scenarios"] if row["id"] not in {"S18", "S19"})
        assert {row["id"] for row in fixtures["scenarios"]} <= by_id.keys()
        expected_s18 = deepcopy(by_id["S18"])
        expected_s18["expected"]["supported_goal_frequency_pairs"] = [
            {"goal_code": goal, "sessions_per_week": frequency}
            for goal in ("cardio_endurance", "lower_body_strength") for frequency in (1, 2, 3)
        ]
        assert next(row for row in fixtures["scenarios"] if row["id"] == "S18") == expected_s18
        actual_s19 = next(row for row in fixtures["scenarios"] if row["id"] == "S19")
        assert actual_s19["expected"] == by_id["S19"]["expected"]
        old_templates = {row["template_key"]: row for row in original["templates"]["entries"]}
        new_templates = {row["template_key"]: row for row in fixtures["templates"]["entries"]}
        for key, old in old_templates.items():
            assert new_templates[key]["goal_code"] == old["goal_code"]
            assert new_templates[key]["sessions_per_week"] == old["sessions_per_week"]
