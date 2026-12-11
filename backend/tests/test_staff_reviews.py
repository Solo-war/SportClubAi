import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest

from backend.tests.publication_helpers import confirm, replace_catalog, sql
from backend.tests.test_current_plan import PATH as CURRENT
from backend.tests.test_plan_requests import PATH as REQUESTS, complete, compose, generate


REVIEWS = "/api/v1/staff/training/reviews"
KNEE = "http://www.example.org/sports-club-ai#KneeInjury"
OTHER_LIMIT = "urn:ai-trainer:fixture:limitation:other"
SHORT = "urn:ai-trainer:fixture:exercise:lower-short"
LONG = "urn:ai-trainer:fixture:exercise:lower-long"
CHANGES = {"expected_review_revision": 1, "outcome": "changes_required", "note": "Уточнить ограничения в анкете"}
EVIDENCE = {
    "expected_review_revision": 1, "outcome": "candidate_evidence_confirmed",
    "note": "Сведения проверены", "exercise_iri": SHORT, "covered_limitation_iris": [KNEE],
}


def seed_account(role, client_id=None):
    script = """
import os
import secrets
import sys
from uuid import UUID
from backend.clients.auth import Client, StaffClientAccess, password_hash
from backend.clients.db import Session

username, role, target = sys.argv[1:]
salt = secrets.token_hex(16)
actor = UUID(username)
with Session.begin() as db:
    db.add(Client(id=actor, username=username, role=role,
                  password_hash=f'{salt}:{password_hash(os.environ["DEMO_PASSWORD"], salt)}'))
    if target:
        db.flush()
        db.add(StaffClientAccess(staff_id=actor, client_id=UUID(target)))
"""
    username = str(uuid4())
    compose("exec", "-T", "-e", "DEMO_PASSWORD", "clients", "python", "-c", script, username, role, client_id or "")
    return username


def log_in(web, username):
    result = web.post("/api/v1/auth/login", json={"username": username, "password": os.environ["DEMO_PASSWORD"]})
    assert result.status_code == 200, result.text


def new_review(web, fixtures, *, limiter=(KNEE,), key="review-source"):
    complete(web, fixtures, limitations_status="declared", limitation_iris=list(limiter))
    response = generate(web, key)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "review_required"
    return result


def review_id(result):
    return result["review"]["review_request_id"]


def resolve(web, result, body, key="staff-decision"):
    return web.post(f"{REVIEWS}/{review_id(result)}/resolve", json=body, headers={"Idempotency-Key": key})


def staff_generate(web, client_id, key="staff-calculation"):
    return web.post(
        f"/api/v1/staff/training/clients/{client_id}/plan-requests", json={"mode": "new_plan"},
        headers={"Idempotency-Key": key},
    )


@pytest.fixture
def review_catalog(fixtures):
    changed = deepcopy(fixtures)
    catalog = changed["synthetic_catalog"]
    catalog["catalog_version"] = "staff-review-test"
    catalog["form_references"]["limitation_iris"].append(OTHER_LIMIT)
    replace_catalog(changed)
    try:
        yield changed
    finally:
        replace_catalog(fixtures)


@pytest.fixture
def review_setup(signed_in, review_catalog):
    result = new_review(signed_in, review_catalog)
    client_id = sql(f"select client_id from plan_requests where id='{result['request_id']}'")[0]["client_id"]
    username = seed_account("staff", client_id)
    with httpx.Client(base_url=signed_in.base_url, timeout=10) as staff:
        log_in(staff, username)
        yield result, client_id, staff, username


def test_gateway_routes_public_staff_api_and_blocks_internal_routes():
    origin = os.environ.get("TEST_ORIGIN", "http://127.0.0.1:5186")
    with httpx.Client(base_url=origin) as anonymous:
        assert anonymous.get(REVIEWS).status_code == 401
        assert anonymous.get("/internal/v1/auth/staff/clients").status_code == 404


def test_queue_lists_only_assigned_reviews_in_stable_pages(signed_in, review_catalog, review_setup):
    first, client_id, staff, _ = review_setup
    second = new_review(signed_in, review_catalog, limiter=(KNEE, OTHER_LIMIT), key="another-context")
    with httpx.Client(base_url=signed_in.base_url) as foreign:
        log_in(foreign, seed_account("client"))
        new_review(foreign, review_catalog)
        assert foreign.get(REVIEWS).status_code == 403
    page = staff.get(REVIEWS, params={"status": "open", "limit": 1, "offset": 0})
    assert page.status_code == 200, page.text
    assert page.json() == {"items": [{
        "review_request_id": review_id(first), "review_revision": 1, "status": "open",
        "client_id": client_id, "first_request_id": first["request_id"], "mode": "new_plan",
        "base_plan_version_id": None, "item_id": None, "reason_codes": ["LIMITATION_EVIDENCE_MISSING"],
        "candidate_iris": [LONG, SHORT], "limitation_iris": [KNEE],
    }], "has_more": True}
    remaining = staff.get(REVIEWS, params={"limit": 1, "offset": 1}).json()
    assert [row["review_request_id"] for row in remaining["items"]] == [review_id(second)]
    assert remaining["has_more"] is False
    assert staff.get(REVIEWS, params={"limit": 101}).status_code == 422


def test_review_changes_are_idempotent_and_visible_without_the_note(signed_in, review_setup):
    original, client_id, staff, _ = review_setup
    first = resolve(staff, original, CHANGES)
    assert first.status_code == 200, first.text
    assert first.json() == {
        "review_request_id": review_id(original), "review_revision": 2, "outcome": "changes_required",
        "status": "resolved", "recalculation_required": False,
    }
    assert resolve(staff, original, CHANGES).json() == first.json()
    changed = resolve(staff, original, CHANGES | {"note": "Другой результат"})
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    saved = signed_in.get(f"{REQUESTS}/{original['request_id']}").json()
    assert saved["diagnostics"] == original["diagnostics"]
    assert saved["review"] == {
        "review_request_id": review_id(original), "status": "resolved",
        "reason_code": "LIMITATION_EVIDENCE_MISSING", "outcome": "changes_required",
    }
    assert signed_in.get(CURRENT).json() == {"current": None}
    fresh = staff_generate(staff, client_id)
    assert fresh.status_code == 201, fresh.text
    assert fresh.json()["request_id"] != original["request_id"]
    assert fresh.json()["review"] == saved["review"]
    assert staff_generate(staff, client_id).status_code == 200
    assert staff.get(REVIEWS).json() == {"items": [], "has_more": False}
    assert staff.get(REVIEWS, params={"status": "resolved"}).json()["items"][0]["review_revision"] == 2


def test_reviews_enforce_client_permissions_even_on_replay(signed_in, review_setup):
    original, client_id, staff, username = review_setup
    assert resolve(signed_in, original, CHANGES).status_code == 403
    assert resolve(staff, original, CHANGES).status_code == 200
    assert staff_generate(staff, client_id).status_code == 201
    removal = """
import sys
from uuid import UUID
from backend.clients.auth import StaffClientAccess
from backend.clients.db import Session
with Session.begin() as db:
    db.delete(db.get(StaffClientAccess, tuple(map(UUID, sys.argv[1:]))))
"""
    compose("exec", "-T", "clients", "python", "-c", removal, username, client_id)
    foreign = resolve(staff, original, CHANGES)
    missing = resolve(staff, {"review": {"review_request_id": str(uuid4())}}, CHANGES)
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    assert staff_generate(staff, client_id).status_code == 404


def test_concurrent_resolutions_write_exactly_one_decision(review_setup):
    original, _, staff, username = review_setup
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(lambda key: resolve(staff, original, CHANGES, key), ["one", "two"]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    rejected = next(response for response in responses if response.status_code == 409)
    assert rejected.json()["error"]["code"] == "REVIEW_REVISION_MISMATCH"
    closed = resolve(staff, original, CHANGES | {"expected_review_revision": 2}, "three")
    assert closed.status_code == 409
    assert sql(f"select reviewer_id, note from plan_review_decisions where review_request_id='{review_id(original)}'") == [
        {"reviewer_id": username, "note": CHANGES["note"]},
    ]


def test_limited_evidence_applies_to_one_candidate_through_execution(signed_in, review_setup):
    original, client_id, staff, _ = review_setup
    response = resolve(staff, original, EVIDENCE)
    assert response.status_code == 200, response.text
    assert response.json()["recalculation_required"] is True
    assert signed_in.get(CURRENT).json() == {"current": None}
    fresh = staff_generate(staff, client_id)
    assert fresh.status_code == 201, fresh.text
    result = fresh.json()
    assert result["status"] == "options_ready"
    assert [option["sessions"][0]["positions"][0]["exercise_iri"] for option in result["options"]] == [SHORT]
    assert any(d["exercise_iri"] == LONG and d["code"] == "LIMITATION_EVIDENCE_MISSING" for d in result["diagnostics"])
    assert confirm(staff, result).status_code == 403
    published = confirm(signed_in, result)
    assert published.status_code == 201, published.text
    checked = signed_in.post(f"{CURRENT}/revalidate", json={"plan_version_id": published.json()["plan_version_id"]})
    assert checked.status_code == 200, checked.text
    assert checked.json()["execution_allowed"] is True


@pytest.mark.parametrize("patch", [{"exercise_iri": "urn:unknown:exercise"}, {"covered_limitation_iris": [OTHER_LIMIT]}])
def test_staff_cannot_confirm_a_candidate_or_limitation_outside_the_review(review_setup, patch):
    original, _, staff, _ = review_setup
    rejected = resolve(staff, original, EVIDENCE | patch)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "OPTION_NOT_ELIGIBLE"
    assert resolve(staff, original, EVIDENCE).status_code == 200


def test_partial_evidence_still_links_the_closed_review(signed_in, review_catalog, review_setup):
    _, _, staff, _ = review_setup
    result = new_review(signed_in, review_catalog, limiter=(KNEE, OTHER_LIMIT), key="two-limitations")
    assert resolve(staff, result, EVIDENCE).status_code == 200
    rerun = generate(signed_in, "partial-coverage").json()
    assert rerun["status"] == "review_required"
    assert review_id(rerun) == review_id(result)
    assert rerun["review"]["status"] == "resolved"


@pytest.mark.parametrize(("changed", "reason"), [
    ("context", "LIMITATION_EVIDENCE_MISSING"),
    ("catalog", "LIMITATION_EVIDENCE_MISSING"),
    ("known-conflict", "KNOWN_CONTRAINDICATION"),
    ("equipment", "EQUIPMENT_UNAVAILABLE"),
    ("duration", "SESSION_TIME_LIMIT_EXCEEDED"),
])
def test_evidence_keeps_current_constraints(signed_in, review_catalog, review_setup, changed, reason):
    original, _, staff, _ = review_setup
    assert resolve(staff, original, EVIDENCE).status_code == 200
    if changed == "context":
        complete(signed_in, review_catalog, limitations_status="declared", limitation_iris=[KNEE],
                 preferred_session_minutes=30)
    else:
        catalog = review_catalog["synthetic_catalog"]
        if changed == "catalog":
            catalog["catalog_version"] = "staff-review-test-new"
        elif changed == "known-conflict":
            catalog["entries"][0]["known_contraindication_iris"] = [KNEE]
        elif changed == "equipment":
            catalog["entries"][0]["required_equipment_ids"] = ["rack"]
        elif changed == "duration":
            catalog["entries"][0]["estimated_position_minutes"] = 33
        replace_catalog(review_catalog)
    assert resolve(staff, original, EVIDENCE).status_code == 200
    rerun = generate(signed_in, "new-inputs").json()
    assert rerun["status"] == "review_required"
    assert rerun["options"] == []
    assert reason in {diagnostic["code"] for diagnostic in rerun["diagnostics"]}
    if changed in {"context", "catalog"}:
        assert review_id(rerun) != review_id(original)


def test_review_is_revalidated_against_current_facts_before_decision(review_catalog, review_setup):
    original, _, staff, _ = review_setup
    catalog = review_catalog["synthetic_catalog"]
    catalog["entries"][0]["known_contraindication_iris"] = [KNEE]
    replace_catalog(review_catalog)
    conflict = resolve(staff, original, EVIDENCE)
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "OPTION_NOT_ELIGIBLE"
    catalog["catalog_version"] = "staff-review-current-catalog"
    catalog["entries"][0]["known_contraindication_iris"] = []
    replace_catalog(review_catalog)
    stale = resolve(staff, original, EVIDENCE)
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "STALE_OPTIONS"


def test_review_catalog_failure_does_not_consume_resolution_key(review_setup):
    original, _, staff, reviewer_id = review_setup
    compose("stop", "catalog")
    try:
        failed = resolve(staff, original, EVIDENCE)
        assert failed.status_code == 503
        assert failed.json()["error"]["code"] == "CATALOG_UNAVAILABLE"
        assert staff.get(REVIEWS).json()["items"][0]["review_revision"] == 1
        assert sql(f"select id from plan_review_decisions where reviewer_id='{reviewer_id}'") == []
        assert sql(f"select key from plan_operation_keys where actor_id='{reviewer_id}'") == []
    finally:
        compose("up", "-d", "--wait", "--no-deps", "catalog")
    assert resolve(staff, original, EVIDENCE).status_code == 200


def test_recalculation_restores_review_scope_for_legacy_request(signed_in, review_setup):
    original, _, staff, _ = review_setup
    sql(f"UPDATE plan_requests SET context_snapshot=NULL WHERE id='{original['request_id']}'")
    fresh = generate(signed_in, "recalculate-legacy")
    assert fresh.status_code == 201, fresh.text
    assert review_id(fresh.json()) == review_id(original)
    task = staff.get(REVIEWS).json()["items"][0]
    assert task["first_request_id"] == original["request_id"]
    assert task["limitation_iris"] == [KNEE]
    accepted = resolve(staff, original, EVIDENCE)
    assert accepted.status_code == 200, accepted.text
