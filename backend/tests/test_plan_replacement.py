import os
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest

from backend.tests.publication_helpers import replace_catalog, sql
from backend.tests.test_current_plan import PATH as CURRENT, published
from backend.tests.test_plan_requests import PATH, complete, compose, generate, get_generation_counts

KNEE_INJURY = "http://www.example.org/sports-club-ai#KneeInjury"
SHORT = "urn:ai-trainer:fixture:exercise:lower-short"
LONG = "urn:ai-trainer:fixture:exercise:lower-long"
REPLACEMENT_MINUTES = {
    LONG: 31,
    "urn:ai-trainer:fixture:exercise:replacement-compact": 19,
    "urn:ai-trainer:fixture:exercise:replacement-medium": 25,
    "urn:ai-trainer:fixture:exercise:replacement-extended": 30,
}


@pytest.fixture
def base_plan(signed_in, fixtures):
    published(signed_in, fixtures)
    return signed_in.get(CURRENT).json()["current"]


def replacement(client, base, key="replace", *, item_id=None):
    return generate(
        client, key, mode="replace_item", base_plan_version_id=base["plan_version_id"],
        item_id=item_id or base["sessions"][0]["positions"][0]["item_id"],
    )


def test_replacement_preserves_every_other_position_and_the_selected_prescription(signed_in, base_plan, fixtures):
    response = replacement(signed_in, base_plan)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["mode"] == "replace_item"
    assert result["base_plan_version_id"] == base_plan["plan_version_id"]
    assert result["item_id"] == base_plan["sessions"][0]["positions"][0]["item_id"]
    assert result["status"] == "options_ready"
    assert len(result["options"]) == 3
    original, untouched = base_plan["sessions"]
    display_names = {entry["exercise_iri"]: entry["display_name"] for entry in fixtures["synthetic_catalog"]["entries"]}
    for option in result["options"]:
        selected, remaining = option["sessions"]
        (position,) = selected["positions"]
        iri = position["exercise_iri"]
        minutes = max(22, REPLACEMENT_MINUTES[iri])
        assert selected["estimated_total_minutes"] == 3 + minutes
        assert selected["weekday"] == 2
        assert selected["overhead_minutes"] == 3
        assert position == {
            "exercise_iri": iri,
            "display_name": display_names[iri],
            "slot_focus": "lower_body_strength", "estimated_position_minutes": minutes,
            "prescription": original["positions"][0]["prescription"],
        }
        assert remaining == {
            "weekday": 5, "estimated_total_minutes": 25, "overhead_minutes": 3,
            "positions": [{k: v for k, v in untouched["positions"][0].items() if k != "item_id"}],
        }
    assert signed_in.get(f"{PATH}/{result['request_id']}").json() == result
    saved = sql(
        f"select context_snapshot from plan_requests where id='{result['request_id']}'"
    )[0]["context_snapshot"]
    assert saved["answers"]["limitation_iris"] == []
    assert saved["context_version"] == result["input_versions"]["context_version"]
    replay = replacement(signed_in, base_plan)
    assert replay.status_code == 200
    assert replay.json() == result


@pytest.mark.parametrize("given_field", ["base_plan_version_id", "item_id"])
def test_one_missing_replacement_field(signed_in, given_field):
    response = generate(signed_in, "replace", mode="replace_item", **{given_field: str(uuid4())})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "MODE_FIELDS_INVALID"


def test_foreign_position_and_foreign_base_are_hidden(signed_in, base_plan, fixtures):
    username = f"replacement-{uuid4().hex}"
    compose("exec", "-T", "-e", "DEMO_PASSWORD", "-e", f"DEMO_USERNAME={username}",
            "clients", "python", "-m", "backend.clients.seed")
    with httpx.Client(base_url=signed_in.base_url) as other:
        auth = other.post("/api/v1/auth/login", json={"username": username, "password": os.environ["DEMO_PASSWORD"]})
        assert auth.status_code == 200, auth.text
        published(other, fixtures)
        foreign = other.get(CURRENT).json()["current"]
    foreign_item = foreign["sessions"][0]["positions"][0]["item_id"]
    mismatch = replacement(signed_in, base_plan, item_id=foreign_item)
    wrong_owner = replacement(signed_in, foreign)
    assert mismatch.status_code == wrong_owner.status_code == 404
    assert mismatch.json() == wrong_owner.json()


def test_stale_owned_version_is_rejected(signed_in, base_plan):
    sql(f"update plans set current_version_id=null where id='{base_plan['plan_id']}'")
    response = replacement(signed_in, base_plan)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "STALE_OPTIONS"


@pytest.mark.parametrize(
    ("catalog_patch", "reason"),
    [
        ({"required_equipment_ids": ["rack"]}, "EQUIPMENT_UNAVAILABLE"),
        ({"exercise_focus": "cardio_endurance"}, "GOAL_MISMATCH"),
    ],
)
def test_replacement_must_meet_slot_constraints(signed_in, base_plan, fixtures, catalog_patch, reason):
    changed = deepcopy(fixtures)
    for entry in changed["synthetic_catalog"]["entries"]:
        if entry["exercise_iri"] in REPLACEMENT_MINUTES:
            entry.update(catalog_patch)
    replace_catalog(changed)
    try:
        response = replacement(signed_in, base_plan)
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["status"] == "no_options"
        assert result["review"]["reason_code"] == reason
        assert result["diagnostics"] == [
            {"exercise_iri": iri, "status": "excluded", "code": reason, "limitation_iri": None}
            for iri in sorted(REPLACEMENT_MINUTES)
        ]
    finally:
        replace_catalog(fixtures)


@pytest.mark.parametrize(("limit", "status"), [(34, "options_ready"), (33, "no_options")])
def test_replacement_obeys_the_inclusive_full_session_limit(signed_in, base_plan, fixtures, limit, status):
    complete(signed_in, fixtures, max_session_minutes=limit)
    changed = deepcopy(fixtures)
    for entry in changed["synthetic_catalog"]["entries"]:
        if entry["exercise_iri"] in REPLACEMENT_MINUTES.keys() - {LONG}:
            entry["estimated_position_minutes"] = 32
    replace_catalog(changed)
    try:
        response = replacement(signed_in, base_plan)
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["status"] == status
        if limit == 33:
            assert result["review"]["reason_code"] == "SESSION_TIME_LIMIT_EXCEEDED"
        else:
            (option,) = result["options"]
            assert option["sessions"][0]["estimated_total_minutes"] == limit
    finally:
        replace_catalog(fixtures)


def test_replacement_checks_other_sessions_for_known_conflicts(signed_in, base_plan, fixtures):
    completed = complete(signed_in, fixtures, limitations_status="declared", limitation_iris=[KNEE_INJURY])
    changed = deepcopy(fixtures)
    entries = {entry["exercise_iri"]: entry for entry in changed["synthetic_catalog"]["entries"]}
    short, long = entries[SHORT], entries[LONG]
    short["known_contraindication_iris"] = [KNEE_INJURY]
    long["evidence"] = {
        "state": "confirmed_for_scope", "context_version": completed["context_version"],
        "covered_limitation_iris": [KNEE_INJURY],
    }
    replace_catalog(changed)
    try:
        response = replacement(signed_in, base_plan)
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["status"] == "no_options"
        assert result["options"] == []
        assert result["review"]["reason_code"] == "KNOWN_CONTRAINDICATION"
        assert {
            "exercise_iri": SHORT, "status": "excluded", "code": "KNOWN_CONTRAINDICATION",
            "limitation_iri": KNEE_INJURY,
        } in result["diagnostics"]
        second = replacement(signed_in, base_plan, key="same-context")
        assert second.status_code == 201, second.text
        assert second.json()["review"]["review_request_id"] == result["review"]["review_request_id"]
        other_slot = replacement(signed_in, base_plan, key="other-slot",
                                 item_id=base_plan["sessions"][1]["positions"][0]["item_id"])
        assert other_slot.status_code == 201, other_slot.text
        assert other_slot.json()["review"]["review_request_id"] != result["review"]["review_request_id"]
    finally:
        replace_catalog(fixtures)


def test_catalog_failure_does_not_save_replacement_or_consume_key(signed_in, base_plan):
    before = get_generation_counts()
    compose("stop", "catalog")
    try:
        response = replacement(signed_in, base_plan)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "CATALOG_UNAVAILABLE"
        assert get_generation_counts() == before
    finally:
        compose("start", "catalog")
    compose("up", "-d", "--wait", "--no-deps", "catalog")
    assert replacement(signed_in, base_plan).status_code == 201


def test_replacement_uses_current_catalog_durations_in_every_session(signed_in, base_plan, fixtures):
    changed = deepcopy(fixtures)
    changed["synthetic_catalog"]["catalog_version"] = "replacement-updated-duration"
    changed["synthetic_catalog"]["entries"][0]["estimated_position_minutes"] = 26
    replace_catalog(changed)
    try:
        response = replacement(signed_in, base_plan)
        assert response.status_code == 201, response.text
        options = response.json()["options"]
        assert len(options) == 3
        for option in options:
            swapped, preserved = option["sessions"]
            swapped_minutes = 3 + max(22, REPLACEMENT_MINUTES[swapped["positions"][0]["exercise_iri"]])
            assert swapped["estimated_total_minutes"] == swapped_minutes
            assert preserved["estimated_total_minutes"] == 29
            assert preserved["positions"][0]["estimated_position_minutes"] == 26
            assert preserved["positions"][0]["prescription"] == base_plan["sessions"][1]["positions"][0]["prescription"]
            assert option["explanation"]["total_preference_distance"] == abs(swapped_minutes - 25) + 4
    finally:
        replace_catalog(fixtures)
