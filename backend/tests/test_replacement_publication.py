from concurrent.futures import ThreadPoolExecutor

from backend.tests.publication_helpers import confirm, sql
from backend.tests.test_plan_publication import prepared


def published_and_replacement(client, fixtures, draft_keys=("replacement-draft",)):
    original = prepared(client, fixtures)
    drafts = [prepared_with_key(client, key) for key in draft_keys]
    response = confirm(client, original)
    assert response.status_code == 201, response.text
    published = response.json()
    current = client.get("/api/v1/plans/current").json()["current"]
    item = current["sessions"][0]["positions"][0]
    for draft in drafts:
        sql(
            "UPDATE plan_requests SET mode='replace_item', "
            f"base_plan_version_id='{published['plan_version_id']}', item_id='{item['item_id']}' "
            f"WHERE id='{draft['request_id']}'"
        )
    return published, drafts, item


def prepared_with_key(client, key):
    response = client.post(
        "/api/v1/plans/requests", json={"mode": "new_plan"}, headers={"Idempotency-Key": key},
    )
    assert response.status_code == 201, response.text
    return response.json()


def accept_replacement(client, published, request, key, index=0, **changes):
    payload = {
        "option_id": request["options"][index]["option_id"],
        "base_plan_version_id": published["plan_version_id"],
    }
    payload.update(changes)
    return client.post(
        f"/api/v1/plans/requests/{request['request_id']}/confirm",
        json=payload, headers={"Idempotency-Key": key},
    )


def test_replacement_advances_existing_plan_and_replays(signed_in, fixtures):
    published, (request,), item = published_and_replacement(signed_in, fixtures)
    accepted = accept_replacement(signed_in, published, request, "replace-first")
    assert accepted.status_code == 201, accepted.text
    replacement = accepted.json()
    assert replacement["plan_id"] == published["plan_id"]
    assert replacement["plan_version_id"] != published["plan_version_id"]
    versions = sql(
        "SELECT id, version_no, status, previous_version_id FROM plan_versions "
        f"WHERE plan_id='{published['plan_id']}' ORDER BY version_no"
    )
    assert [(row["version_no"], row["status"]) for row in versions] == [(1, "superseded"), (2, "active")]
    assert versions[1]["previous_version_id"] == versions[0]["id"]
    assert sql(f"SELECT exercise_iri FROM plan_items WHERE id='{item['item_id']}'") == [
        {"exercise_iri": item["exercise_iri"]},
    ]
    assert sql(f"SELECT replaces_item_id FROM plan_items WHERE replaces_item_id='{item['item_id']}'") == [
        {"replaces_item_id": item["item_id"]},
    ]
    for key in ("replace-first", "replace-retry"):
        replay = accept_replacement(signed_in, published, request, key)
        assert replay.status_code == 200 and replay.json() == replacement
    changed = accept_replacement(
        signed_in, published, request, "replace-first", base_plan_version_id=replacement["plan_version_id"],
    )
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_legacy_replacement_snapshot_replays_but_confirmation_requires_recalculation(signed_in, fixtures):
    import json
    from copy import deepcopy

    from backend.tests.publication_helpers import replace_catalog
    from backend.tests.test_plan_requests import PATH, compose, generate

    baseline = prepared(signed_in, fixtures)
    legacy = deepcopy(fixtures)
    catalog = legacy["synthetic_catalog"]
    catalog["catalog_version"] = "demo-synthetic-1"
    catalog["entries"] = [
        entry for entry in catalog["entries"] if entry["exercise_iri"] in {
            "urn:ai-trainer:fixture:exercise:lower-short", "urn:ai-trainer:fixture:exercise:lower-long",
        }
    ]
    templates = legacy["templates"]
    templates["template_version"] = "demo-template-1"
    templates["entries"] = [
        entry for entry in templates["entries"] if entry["template_key"] in {"template_short", "template_long"}
    ]
    for template in templates["entries"]:
        for slot in template["session_template"]["slots"]:
            slot.pop("replacement_pool_iris", None)

    script = """
import json
import sys
from unittest.mock import patch
from uuid import UUID

from starlette.testclient import TestClient

from backend.training.clients import check_session
from backend.training.db import Session
from backend.training.main import app
from backend.training.models import PlanRequest

with Session() as db:
    actor = db.get(PlanRequest, UUID(sys.argv[1])).client_id
app.dependency_overrides[check_session] = lambda: actor

def post(client, route, key, payload):
    response = client.post(route, json=payload, headers={"Idempotency-Key": key})
    assert response.status_code == 201, response.text
    return response.json()

with patch("backend.catalog.main.demo_data", return_value=json.loads(sys.argv[2])), TestClient(app) as client:
    requests = "/api/v1/plans/requests"
    initial = post(client, requests, "legacy-primary", {"mode": "new_plan"})
    published = post(client, f"{requests}/{initial['request_id']}/confirm", "legacy-publish", {
        "option_id": initial["options"][0]["option_id"],
    })
    current = client.get("/api/v1/plans/current").json()["current"]
    payload = {
        "mode": "replace_item", "base_plan_version_id": current["plan_version_id"],
        "item_id": current["sessions"][0]["positions"][0]["item_id"],
    }
    draft = post(client, requests, "legacy-replacement", payload)
    print(json.dumps([published, payload, draft]))
"""
    try:
        replace_catalog(legacy)
        published, payload, draft = json.loads(compose(
            "exec", "-T", "training", "python", "-c", script, baseline["request_id"], json.dumps(legacy),
        ).stdout)
    finally:
        replace_catalog(fixtures)

    assert draft["input_versions"]["catalog_version"] == "demo-synthetic-1"
    assert draft["input_versions"]["template_version"] == "demo-template-1"
    assert len(draft["options"]) == 1
    replay = generate(signed_in, "legacy-replacement", **payload)
    assert replay.status_code == 200 and replay.json() == draft
    assert signed_in.get(f"{PATH}/{draft['request_id']}").json() == draft

    rejected = accept_replacement(signed_in, published, draft, "confirm-legacy")
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "STALE_OPTIONS"
    current = signed_in.get("/api/v1/plans/current").json()["current"]
    assert current["plan_version_id"] == published["plan_version_id"]

    fresh = generate(signed_in, "recalculate-legacy", **payload)
    assert fresh.status_code == 201, fresh.text
    replacement = fresh.json()
    assert replacement["input_versions"]["catalog_version"] == fixtures["synthetic_catalog"]["catalog_version"]
    assert replacement["input_versions"]["template_version"] == fixtures["templates"]["template_version"]
    assert len(replacement["options"]) == 3
    accepted = accept_replacement(signed_in, published, replacement, "confirm-recalculated")
    assert accepted.status_code == 201, accepted.text


def test_concurrent_replacement_choices_publish_once(signed_in, fixtures):
    published, (request,), _ = published_and_replacement(signed_in, fixtures)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(accept_replacement, signed_in, published, request, "choice-one", 0)
        second = pool.submit(accept_replacement, signed_in, published, request, "choice-two", 1)
        responses = sorted((first.result(), second.result()), key=lambda response: response.status_code)
    assert [response.status_code for response in responses] == [201, 409]
    assert responses[1].json()["error"]["code"] == "REQUEST_ALREADY_CONFIRMED"


def test_concurrent_requests_for_same_base_reject_stale_loser(signed_in, fixtures):
    published, (first_request, second_request), _ = published_and_replacement(
        signed_in, fixtures, ("draft-one", "draft-two"),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(accept_replacement, signed_in, published, first_request, "confirm-one")
        second = pool.submit(accept_replacement, signed_in, published, second_request, "confirm-two")
        responses = sorted((first.result(), second.result()), key=lambda response: response.status_code)
    assert [response.status_code for response in responses] == [201, 409]
    assert responses[1].json()["error"]["code"] == "STALE_OPTIONS"
    assert sql(f"SELECT count(*) AS count FROM plan_versions WHERE plan_id='{published['plan_id']}'") == [
        {"count": 2},
    ]


def test_replacement_failure_rolls_back_old_pointer_and_key(signed_in, fixtures):
    from backend.tests.test_plan_requests import compose

    published, (request,), _ = published_and_replacement(signed_in, fixtures)
    script = """
import sys
from unittest.mock import patch
from uuid import UUID
from starlette.testclient import TestClient
from backend.common import ApiError
from backend.training import publication
from backend.training.clients import check_session
from backend.training.db import Session
from backend.training.main import app
from backend.training.models import PlanRequest

request_id, option_id, base_id = sys.argv[1:]
with Session() as db:
    actor = db.get(PlanRequest, UUID(request_id)).client_id
app.dependency_overrides[check_session] = lambda: actor
original = publication.persist_version

def fail_after_rows(*args):
    original(*args)
    raise ApiError(503, "CHECK_UNAVAILABLE", "Injected failure before commit")

with patch.object(publication, "persist_version", fail_after_rows), TestClient(app) as client:
    response = client.post(
        f"/api/v1/plans/requests/{request_id}/confirm",
        json={"option_id": option_id, "base_plan_version_id": base_id},
        headers={"Idempotency-Key": "failed-replacement"},
    )
    assert response.status_code == 503, response.text
"""
    compose(
        "exec", "-T", "training", "python", "-c", script,
        request["request_id"], request["options"][0]["option_id"], published["plan_version_id"],
    )
    current = signed_in.get("/api/v1/plans/current").json()["current"]
    assert current["plan_version_id"] == published["plan_version_id"]
    assert current["version_status"] == "active"
    version_count = sql(f"SELECT count(*) AS count FROM plan_versions WHERE plan_id='{published['plan_id']}'")
    assert version_count == [{"count": 1}]
    assert accept_replacement(signed_in, published, request, "failed-replacement").status_code == 201


def test_confirmation_rechecks_conflict_in_unchanged_position(signed_in, fixtures):
    from copy import deepcopy

    from backend.tests.publication_helpers import replace_catalog
    from backend.tests.test_plan_requests import complete

    limitation = fixtures["synthetic_catalog"]["form_references"]["limitation_iris"][0]
    profile = complete(signed_in, fixtures, limitations_status="declared", limitation_iris=[limitation])
    changed = deepcopy(fixtures)
    for entry in changed["synthetic_catalog"]["entries"]:
        entry["evidence"] = {
            "state": "confirmed_for_scope", "context_version": profile["context_version"],
            "covered_limitation_iris": [limitation],
        }
    replace_catalog(changed)
    try:
        prepared = prepared_with_key(signed_in, "initial-with-evidence")
        published = confirm(signed_in, prepared).json()
        current = signed_in.get("/api/v1/plans/current").json()["current"]
        replaced, unchanged = current["sessions"]
        input_body = {
            "mode": "replace_item", "base_plan_version_id": published["plan_version_id"],
            "item_id": replaced["positions"][0]["item_id"],
        }
        request_response = signed_in.post(
            "/api/v1/plans/requests", json=input_body, headers={"Idempotency-Key": "recalculate"},
        )
        assert request_response.status_code == 201, request_response.text
        request = request_response.json()
        assert request["status"] == "options_ready"

        unchanged_iri = unchanged["positions"][0]["exercise_iri"]
        unchanged_entry = next(
            entry for entry in changed["synthetic_catalog"]["entries"] if entry["exercise_iri"] == unchanged_iri
        )
        unchanged_entry["known_contraindication_iris"] = [limitation]
        replace_catalog(changed)
        rejected = accept_replacement(signed_in, published, request, "conflict-at-confirmation")
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["error"]["code"] == "OPTION_NOT_ELIGIBLE"
        plan_id = published["plan_id"]
        assert sql(f"SELECT count(*) AS count FROM plan_versions WHERE plan_id='{plan_id}'") == [{"count": 1}]
    finally:
        replace_catalog(fixtures)
