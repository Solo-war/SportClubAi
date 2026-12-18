import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from backend.tests.test_questionnaire import PATH as QUESTIONNAIRE, save

PATH = "/api/v1/plans/requests"


def compose(*args):
    return subprocess.run(
        ["docker", "compose", "-p", os.environ["TEST_COMPOSE_PROJECT"], *args],
        check=True, text=True, capture_output=True,
    )


def current_context(client):
    response = client.get(QUESTIONNAIRE)
    assert response.status_code == 200
    return response.json()


def complete(client, fixtures, **patch):
    result = save(client, fixtures["clients"]["demo_client"]["answers"] | patch)
    assert result.status_code == 200, result.text
    return result.json()


def generate(client, key="attempt-1", **payload):
    return client.post(PATH, json={"mode": "new_plan"} | payload, headers={"Idempotency-Key": key})


def get_counts(request_id):
    script = """
import sys
import json
from uuid import UUID
from sqlalchemy import text
from backend.training.db import Session
with Session() as db:
    client = db.execute(text("select client_id from plan_requests where id=:id"), {"id": UUID(sys.argv[1])}).scalar_one()
    counts = [db.execute(text(f"select count(*) from {table} where {column}=:client"), {"client": client}).scalar_one()
              for table, column in (("plan_requests", "client_id"), ("plan_review_requests", "client_id"),
                                    ("plan_operation_keys", "actor_id"))]
    print(json.dumps(counts))
"""
    return json.loads(compose("exec", "-T", "training", "python", "-c", script, request_id).stdout)


def get_generation_counts():
    script = """
import json
from sqlalchemy import text
from backend.training.db import Session
with Session() as db:
    print(json.dumps([db.execute(text(f"select count(*) from {table}")).scalar_one()
                      for table in ("plan_requests", "plan_review_requests", "plan_operation_keys")]))
"""
    return json.loads(compose("exec", "-T", "training", "python", "-c", script).stdout)


def test_s01_saved_snapshot(signed_in, fixtures):
    completed = complete(signed_in, fixtures)
    first = generate(signed_in)
    assert first.status_code == 201, first.text
    result = first.json()
    assert result["status"] == "options_ready"
    assert result["input_versions"]["context_version"] == completed["context_version"]
    assert result["confirmation"] is None
    assert [o["sessions"][0]["estimated_total_minutes"] for o in result["options"]] == [25, 35]
    assert [o["sessions"][0]["positions"][0]["exercise_iri"] for o in result["options"]] == [
        "urn:ai-trainer:fixture:exercise:lower-short",
        "urn:ai-trainer:fixture:exercise:lower-long",
    ]
    assert all([s["weekday"] for s in o["sessions"]] == [2, 5] for o in result["options"])
    assert signed_in.get(f"{PATH}/{result['request_id']}").json() == result
    assert get_counts(result["request_id"]) == [1, 0, 1]


def test_s02_saved_order(signed_in, fixtures):
    complete(signed_in, fixtures, preferred_session_minutes=35)
    result = generate(signed_in).json()
    assert [o["sessions"][0]["estimated_total_minutes"] for o in result["options"]] == [35, 25]


def test_production_templates_collect_and_validate_both_exercise_pools(tmp_path, fixtures):
    from backend.training.templates import TemplateLoadError, load_templates, template_exercise_iris

    template = fixtures["templates"]["entries"][0]
    slot = template["session_template"]["slots"][0]
    slot["exercise_pool_iris"] = ["urn:test:primary"]
    slot["replacement_pool_iris"] = ["urn:test:replacement"]
    path = tmp_path / "templates.json"
    path.write_text(json.dumps({"template_version": "test", "entries": [template]}))

    iris = template_exercise_iris(path)
    assert iris == {"urn:test:primary", "urn:test:replacement"}
    for unknown in iris:
        with pytest.raises(TemplateLoadError, match=unknown):
            load_templates(path, exercise_iris=iris - {unknown}, source="production")
    assert load_templates(path, exercise_iris=iris, source="production").entries


def test_s04_exact_and_new_key(signed_in, fixtures):
    complete(signed_in, fixtures, max_session_minutes=20, preferred_session_minutes=None)
    first = generate(signed_in)
    replay = generate(signed_in)
    fresh = generate(signed_in, "attempt-2")
    assert [response.status_code for response in (first, replay, fresh)] == [201, 200, 201]
    a, b = first.json(), fresh.json()
    assert replay.json() == a
    assert a["status"] == "no_options"
    assert a["options"] == []
    assert a["review"]["reason_code"] == "SESSION_TIME_LIMIT_EXCEEDED"
    assert a["request_id"] != b["request_id"]
    assert a["review"]["review_request_id"] == b["review"]["review_request_id"]
    assert get_counts(a["request_id"]) == [2, 1, 2]


def test_known_conflict_diagnostics_include_limitation_iri_and_dedupe_review(signed_in, fixtures):
    import copy
    from backend.tests.publication_helpers import replace_catalog

    iri = "http://www.example.org/sports-club-ai#KneeInjury"
    changed = copy.deepcopy(fixtures)
    changed["synthetic_catalog"]["catalog_version"] = "demo-synthetic-known-conflict"
    for candidate in changed["synthetic_catalog"]["entries"]:
        candidate["known_contraindication_iris"] = [iri]
    replace_catalog(changed)
    try:
        complete(signed_in, fixtures, limitations_status="declared", limitation_iris=[iri])
        first = generate(signed_in, "conflict-one")
        second = generate(signed_in, "conflict-two")
        assert first.status_code == second.status_code == 201
        result = first.json()
        assert result["options"] == []
        assert any(
            item["code"] == "KNOWN_CONTRAINDICATION" and item["limitation_iri"] == iri
            for item in result["diagnostics"]
        )
        assert result["review"]["status"] == "open"
        assert second.json()["review"]["review_request_id"] == result["review"]["review_request_id"]
    finally:
        replace_catalog(fixtures)


def test_s06_incomplete(signed_in, fixtures):
    completed = complete(signed_in, fixtures)
    draft = save(signed_in, {"limitations_status": "unknown"}, "draft").json()
    assert draft["context_version"] != completed["context_version"]
    assert draft["profile_version"] == completed["profile_version"]
    failed = generate(signed_in)
    assert failed.status_code == 409
    assert failed.json()["error"]["code"] == "PROFILE_INCOMPLETE"
    assert signed_in.post(QUESTIONNAIRE + "/discard-draft", json={"expected_revision_id": draft["revision_id"]}).status_code == 200
    result = generate(signed_in)
    assert result.status_code == 201
    assert get_counts(result.json()["request_id"]) == [1, 0, 1]


def test_s07_retry_after_recovery(signed_in, fixtures):
    complete(signed_in, fixtures)
    before = get_generation_counts()
    compose("stop", "catalog")
    try:
        failed = generate(signed_in)
        assert failed.status_code == 503
        assert failed.json()["error"]["code"] == "CATALOG_UNAVAILABLE"
        assert get_generation_counts() == before
    finally:
        compose("start", "catalog")
    for _ in range(25):
        result = generate(signed_in)
        if result.status_code != 503:
            break
        time.sleep(0.2)
    assert result.status_code == 201
    assert get_counts(result.json()["request_id"]) == [1, 0, 1]


def test_s19_frequency_now_supported(signed_in, fixtures):
    complete(signed_in, fixtures, sessions_per_week=1)
    result = generate(signed_in)
    assert result.status_code == 201
    assert result.json()["status"] == "options_ready"
    # The no-template diagnostic is still covered by test_s04_and_s19_diagnostics,
    # with a deliberately reduced template catalog.


def test_foreign_read_404(signed_in, fixtures):
    complete(signed_in, fixtures)
    result = generate(signed_in).json()
    path = f"{PATH}/{result['request_id']}"
    with httpx.Client(base_url=signed_in.base_url) as other:
        assert other.get(path).status_code == 401
        username = "other-" + result["request_id"]
        compose("exec", "-T", "-e", "DEMO_PASSWORD", "-e", f"DEMO_USERNAME={username}",
                "clients", "python", "-m", "backend.clients.seed")
        assert other.post("/api/v1/auth/login", json={"username": username, "password": os.environ["DEMO_PASSWORD"]}).status_code == 200
        assert other.get(path).status_code == 404


def test_concurrent_keys(signed_in, fixtures):
    complete(signed_in, fixtures, max_session_minutes=20, preferred_session_minutes=None)
    with ThreadPoolExecutor(max_workers=4) as executor:
        responses = list(executor.map(lambda key: generate(signed_in, key), ["one", "one", "two", "two"]))
    assert sorted(response.status_code for response in responses) == [200, 200, 201, 201]
    results = [response.json() for response in responses]
    assert len({result["request_id"] for result in results}) == 2
    assert len({result["review"]["review_request_id"] for result in results}) == 1
    assert get_counts(results[0]["request_id"]) == [2, 1, 2]


def test_payload_fingerprint_mismatch(signed_in, fixtures):
    complete(signed_in, fixtures)
    assert generate(signed_in).status_code == 201
    response = generate(signed_in, mode="replace_item")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert generate(signed_in, "new", mode="replace_item").status_code == 422


def test_clients_outage_preserves_logical_attempt(signed_in, fixtures):
    complete(signed_in, fixtures)
    compose("stop", "clients")
    try:
        failed = generate(signed_in)
        assert failed.status_code == 503
        assert failed.json()["error"]["code"] == "PROFILE_SERVICE_UNAVAILABLE"
    finally:
        compose("start", "clients")
        # Docker may assign a new address while the service is stopped.
        compose("exec", "-T", "gateway", "nginx", "-s", "reload")
    for _ in range(25):
        result = generate(signed_in)
        if result.status_code != 503:
            break
        time.sleep(0.2)
    assert result.status_code == 201
    assert get_counts(result.json()["request_id"]) == [1, 0, 1]
