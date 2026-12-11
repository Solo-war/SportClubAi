import json
import shutil
from pathlib import Path

import pytest

from backend.catalog.verify_ontology import ReasoningReport, VerificationError, verify_ontology


_ROOT_OWL = (
    Path(__file__).parents[1].parent
    / "AI_Trainer_Implementation_Context_Consolidated"
    / "ontology"
    / "sports_club_ai_v2_2.owl"
)
OWL = _ROOT_OWL if _ROOT_OWL.is_file() else Path("/app/ontology/sports_club_ai_v2_2.owl")


def test_pellet_v22_consequences():
    if shutil.which("java") is None:
        pytest.skip("Pellet integration requires the JRE in the ontology-verifier image")
    report = verify_ontology(OWL, include_boundary_fixtures=True)

    expected = {
        "petrov_has_contraindicated_squats": True,
        "petrov_safe_exercise_swap": True,
        "volkova_needs_load_adjustment": True,
        "sidorov_needs_retention_intervention": True,
        "smirnov_needs_retention_intervention": True,
        "petrov_no_load_adjustment": True,
        "petrov_no_retention_intervention": True,
        "boundary_7_days_0_50_retention": True,
        "negative_6_days_0_50_no_retention": True,
        "negative_7_days_0_49_no_retention": True,
        "negative_absent_risk_no_retention": True,
    }
    assert report.ontology_digest
    assert report.assertions == expected
    assert report.consistent is True
    assert report.unsatisfiable_classes == ()


def test_missing_ontology_fails_without_invoking_pellet(tmp_path):
    with pytest.raises(VerificationError, match="does not exist"):
        verify_ontology(tmp_path / "missing.owl")


def test_report_is_machine_readable_and_fails_for_missing_assertion():
    report = ReasoningReport(
        ontology_digest="abc123",
        consistent=True,
        unsatisfiable_classes=(),
        assertions={"expected_consequence": False},
    )

    output = report.as_json()
    assert json.loads(json.dumps(output)) == {
        "ontology_digest": "abc123",
        "consistent": True,
        "unsatisfiable_classes": [],
        "assertions": {"expected_consequence": False},
        "passed": False,
    }
