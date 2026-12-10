from concurrent.futures import ThreadPoolExecutor

PATH = "/api/v1/clients/me/questionnaire"


def save(client, answers, mode="complete", revision=None):
    if revision is None:
        revision = client.get(PATH).json().get("revision_id")
    return client.put(PATH, json={
        "answers": answers, "save_as": mode, "expected_revision_id": revision,
    })


def test_complete_s01(signed_in, fixtures):
    state = signed_in.get(PATH)
    assert state.status_code == 200
    assert state.json()["status"] == "missing"
    assert state.json()["revision_id"] is None
    assert state.json()["profile_version"] is None
    result = save(signed_in, fixtures["clients"]["demo_client"]["answers"])
    assert result.status_code == 200
    data = result.json()
    assert data["status"] == "completed"
    assert data["profile"]["training_level"] == "beginner"
    assert data["profile"]["profile_rule_version"] == "profile-mvp-1"
    assert data["profile"]["explanation"]
    assert signed_in.get(PATH).json() == data


def test_declared_without_limitations_s05(signed_in, fixtures):
    answers = fixtures["clients"]["demo_client"]["answers"]
    before = signed_in.get(PATH).json()
    result = save(signed_in, answers | {"limitations_status": "declared"})
    assert result.status_code == 422
    assert result.json()["error"]["code"] == "INVALID_INPUT"
    assert {"field": "limitation_iris", "code": "REQUIRED_FOR_DECLARED"} in result.json()["error"]["field_errors"]
    for field, value in (("available_weekdays", [2, 2]), ("preferred_session_minutes", 36)):
        assert save(signed_in, answers | {field: value}).status_code == 422
    assert save(signed_in, {k: v for k, v in answers.items() if k != "available_equipment_ids"}).status_code == 422
    assert signed_in.get(PATH).json() == before


def test_draft_preserves_profile_s06(signed_in, fixtures):
    answers = fixtures["clients"]["demo_client"]["answers"]
    completed = save(signed_in, answers).json()
    draft = save(signed_in, answers | {"limitations_status": "unknown"}, "draft").json()
    assert draft["status"] == "draft"
    assert draft["profile"] == completed["profile"]
    assert draft["context_version"] != completed["context_version"]
    assert draft["readiness"] == "incomplete"
    result = signed_in.post(PATH + "/discard-draft", json={"expected_revision_id": draft["revision_id"]})
    assert result.status_code == 200
    assert result.json()["profile_version"] == completed["profile_version"]
    assert result.json()["context_version"] != draft["context_version"]
    assert result.json()["readiness"] == "ready"


def test_concurrent_saves_reject_stale_revision(signed_in, fixtures):
    answers = fixtures["clients"]["demo_client"]["answers"]
    revision = save(signed_in, answers).json()["revision_id"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(
            lambda preferred: save(signed_in, answers | {"preferred_session_minutes": preferred}, "draft", revision),
            (25, 30),
        ))
    assert sorted(result.status_code for result in results) == [200, 409]
    stale = next(result for result in results if result.status_code == 409)
    winner = next(result for result in results if result.status_code == 200)
    assert stale.json()["error"]["code"] == "QUESTIONNAIRE_REVISION_MISMATCH"
    assert signed_in.get(PATH).json()["revision_id"] == winner.json()["revision_id"]


def test_discard_first_draft(signed_in):
    draft = save(signed_in, {}, "draft").json()
    response = signed_in.post(PATH + "/discard-draft", json={"expected_revision_id": draft["revision_id"]})
    assert response.status_code == 200
    assert response.json()["status"] == "missing"
    assert response.json()["profile_version"] is None


def test_malformed_request_uses_error_envelope(signed_in):
    response = signed_in.put(PATH, json={"save_as": "complete", "answers": {}})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_INPUT"
    assert {"field": "expected_revision_id", "code": "MISSING"} in response.json()["error"]["field_errors"]
