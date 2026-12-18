import httpx
import pytest


CARDIO = "cardio_endurance"
CARDIO_EXERCISE = "urn:ai-trainer:fixture:exercise:cardio-steady"


def test_form_options_s18(signed_in, fixtures):
    path = "/api/v1/plans/form-options"
    with httpx.Client(base_url=signed_in.base_url) as anonymous:
        assert anonymous.get(path).status_code == 401
    result = signed_in.get(path)
    assert result.status_code == 200
    data = result.json()
    expected = next(case["expected"] for case in fixtures["scenarios"] if case["id"] == "S18")
    assert data["supported_goal_frequency_pairs"] == expected["supported_goal_frequency_pairs"]
    assert data["supported_goal_frequency_pairs"] == [
        {"goal_code": goal, "sessions_per_week": frequency}
        for goal in (CARDIO, "lower_body_strength") for frequency in (1, 2, 3)
    ]
    assert expected["reference_contains_limitation_iri"] in {item["id"] for item in data["limitations"]}
    assert {item["id"] for item in data["equipment"]} == {"synthetic_mat", "synthetic_band"}
    assert len(data["limitations"]) >= 2


@pytest.mark.parametrize("goal", ["lower_body_strength", CARDIO])
@pytest.mark.parametrize("frequency", [1, 2, 3])
def test_demo_training_schedule_1_2_3(signed_in, fixtures, goal, frequency):
    from backend.tests.test_plan_requests import complete, generate

    days = [1, 3, 5][:frequency]
    complete(signed_in, fixtures, goal_code=goal, sessions_per_week=frequency, available_weekdays=days,
             available_equipment_ids=["synthetic_mat", "synthetic_band"])
    response = generate(signed_in)
    assert response.status_code == 201
    result = response.json()
    assert result["status"] == "options_ready"
    assert all([session["weekday"] for session in option["sessions"]] == days for option in result["options"])


def test_synthetic_cardio_plans_require_evidence_for_declared_limitations(signed_in, fixtures):
    from backend.tests.publication_helpers import confirm
    from backend.tests.test_plan_requests import complete, generate

    complete(signed_in, fixtures, goal_code=CARDIO)
    initial = generate(signed_in)
    assert initial.status_code == 201, initial.text
    ready = initial.json()
    assert ready["status"] == "options_ready"
    assert {
        (position["slot_focus"], position["exercise_iri"])
        for option in ready["options"] for session in option["sessions"] for position in session["positions"]
    } == {(CARDIO, CARDIO_EXERCISE)}

    limitation = fixtures["synthetic_catalog"]["form_references"]["limitation_iris"][0]
    complete(signed_in, fixtures, goal_code=CARDIO, limitations_status="declared", limitation_iris=[limitation])
    blocked = confirm(signed_in, ready)
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "STALE_OPTIONS"
    reviewed = generate(signed_in, "cardio-with-limitation").json()
    assert reviewed["status"] == "review_required"
    assert reviewed["options"] == []
    assert reviewed["review"]["reason_code"] == "LIMITATION_EVIDENCE_MISSING"
    assert signed_in.get("/api/v1/plans/current").json()["current"] is None


def test_owl_without_approved_templates_does_not_offer_synthetic_cardio(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.catalog.main import app as catalog
    from backend.training import main as training

    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.setenv("SERVICE_KEY", "owl-test-service")
    monkeypatch.setattr(training, "check_session", lambda request: None)
    headers = {"X-Service-Key": "owl-test-service"}
    with TestClient(catalog) as catalog_client:
        references = catalog_client.get("/internal/v1/catalog/form-references", headers=headers)
        assert references.status_code == 200, references.text
        assert CARDIO_EXERCISE not in references.json()["exercise_iris"]
        monkeypatch.setattr(training, "references", references.json)
        with TestClient(training.app) as training_client:
            response = training_client.get("/api/v1/plans/form-options")
            assert response.status_code == 200, response.text
            assert response.json()["supported_goal_frequency_pairs"] == []


def test_catalog_unavailable():
    from unittest.mock import patch

    from fastapi.testclient import TestClient
    from backend.training.main import app

    request = httpx.Request("GET", "http://catalog/internal/v1/catalog/form-references")
    with (
        patch("backend.training.main.check_session"),
        patch.dict("os.environ", {"CATALOG_URL": "http://catalog", "SERVICE_KEY": "test-key"}),
        patch("backend.catalog.client.httpx.get", side_effect=httpx.ConnectError("unavailable", request=request)),
        TestClient(app) as client,
    ):
        result = client.get("/api/v1/plans/form-options")
    assert result.status_code == 503
    assert result.json()["error"]["code"] == "CATALOG_UNAVAILABLE"
