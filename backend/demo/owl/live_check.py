"""Run inside the isolated training container after seeding the owl-live account."""
import json
from pathlib import Path
from uuid import uuid4

import httpx

clients = "http://clients:8000"
training = "http://training:8000"
questionnaire = "/api/v1/clients/me/questionnaire"
answers = json.loads((Path(__file__).parents[1] / "fixtures.json").read_text())["clients"]["demo_client"]["answers"]
with httpx.Client(timeout=10) as client:
    response = client.post(clients + "/api/v1/auth/login", json={"username": "owl-live", "password": "owl-live-password"})
    response.raise_for_status()
    cookies = dict(client.cookies)
    response = client.get(training + "/api/v1/plans/form-options", cookies=cookies)
    response.raise_for_status()
    assert {"goal_code": "lower_body_strength", "sessions_per_week": 2} in response.json()["supported_goal_frequency_pairs"]
    response = client.get(clients + questionnaire)
    response.raise_for_status()
    response = client.put(clients + questionnaire, json={"answers": answers, "save_as": "complete", "expected_revision_id": response.json()["revision_id"]})
    response.raise_for_status()
    response = client.post(training + "/api/v1/plans/requests", cookies=cookies, json={"mode": "new_plan"}, headers={"Idempotency-Key": str(uuid4())})
    response.raise_for_status()
    result = response.json()
    assert result["input_versions"]["dataset_origin"] == "educational_fixture"
    assert result["status"] == "review_required" and not result["options"]
    assert {item["exercise_iri"].rsplit("#", 1)[-1] for item in result["diagnostics"] if item["code"] == "CATALOG_DATA_INCOMPLETE"} >= {"squats", "glute_bridge"}
    response = client.get(clients + questionnaire)
    response.raise_for_status()
    answers["limitations_status"] = "declared"
    answers["limitation_iris"] = ["http://www.example.org/sports-club-ai#KneeInjury"]
    response = client.put(clients + questionnaire, json={"answers": answers, "save_as": "complete", "expected_revision_id": response.json()["revision_id"]})
    response.raise_for_status()
    response = client.post(training + "/api/v1/plans/requests", cookies=cookies, json={"mode": "new_plan"}, headers={"Idempotency-Key": str(uuid4())})
    response.raise_for_status()
    result = response.json()
    assert not result["options"]
    assert any(item["code"] == "KNOWN_CONTRAINDICATION" and item["exercise_iri"].endswith("#squats") for item in result["diagnostics"])
    assert any(item["code"] == "CATALOG_DATA_INCOMPLETE" and item["exercise_iri"].endswith("#glute_bridge") for item in result["diagnostics"])
    print("OWL HTTP: учебное происхождение и проверка неполных фактов подтверждены")
