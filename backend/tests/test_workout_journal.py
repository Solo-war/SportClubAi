from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx

from backend.tests.test_current_plan import PATH as CURRENT, published
from backend.tests.test_replacement_publication import accept_replacement, published_and_replacement
from backend.tests.test_staff_reviews import log_in, seed_account


WORKOUTS = "/api/v1/workouts"
SESSIONS = WORKOUTS + "/plan-sessions"


def workout(plan_version_id, session, started_at=None):
    item = session["positions"][0]
    return {
        "plan_version_id": plan_version_id,
        "plan_session_id": session["session_id"],
        "started_at": (started_at or datetime.now(timezone.utc)).isoformat(),
        "rpe": 0,
        "high_fatigue": None,
        "results": [result_for(item)],
    }


def result_for(item):
    timed = item["prescription"]["kind"] == "timed"
    return {
        "item_id": item["item_id"], "completed_sets": 2,
        "reps": None if timed else 12, "duration_seconds": 25 if timed else None,
    }


def record(web, body, key="workout-1"):
    return web.post(WORKOUTS, json=body, headers={"Idempotency-Key": key})


def test_logs_superseded_version_with_zero_rpe(signed_in, fixtures):
    original, (draft,), _ = published_and_replacement(signed_in, fixtures)
    old_version = original["plan_version_id"]
    original_session = signed_in.get(CURRENT).json()["current"]["sessions"][0]
    body = workout(old_version, original_session)
    assert accept_replacement(signed_in, original, draft, "replacement").status_code == 201
    before = signed_in.get(CURRENT).json()["current"]
    assert before["plan_version_id"] != old_version

    saved = record(signed_in, body)
    assert saved.status_code == 201, saved.text
    saved = saved.json()
    assert saved["plan_version_id"] == old_version
    assert saved["version_no"] == 1
    assert saved["rpe"] == 0
    assert saved["high_fatigue"] is None
    item = original_session["positions"][0]
    assert saved["results"] == [{
        **body["results"][0], "exercise_iri": item["exercise_iri"], "display_name": item["display_name"],
    }]
    assert signed_in.get(CURRENT).json()["current"] == before

    first = signed_in.get(SESSIONS, params={"limit": 1})
    assert first.status_code == 200, first.text
    assert first.json()["has_more"] is True
    assert first.json()["items"][0]["plan_version_id"] == before["plan_version_id"]
    assert first.json()["items"][0]["plan_session_id"] == before["sessions"][-1]["session_id"]
    historical = signed_in.get(SESSIONS, params={"offset": len(before["sessions"])}).json()
    assert historical["has_more"] is False
    matching = next(row for row in historical["items"] if row["plan_session_id"] == body["plan_session_id"])
    assert matching["plan_version_id"] == old_version
    assert matching["version_no"] == 1
    assert matching["positions"][0] == {
        field: item[field] for field in ("item_id", "exercise_iri", "display_name", "prescription")
    }


def test_rejects_cross_plan_references_without_disclosing_foreign_positions(signed_in, fixtures):
    own = published(signed_in, fixtures)
    first, second = signed_in.get(CURRENT).json()["current"]["sessions"]
    body = workout(own["plan_version_id"], first)
    with httpx.Client(base_url=signed_in.base_url) as foreign:
        log_in(foreign, seed_account("client"))
        other = published(foreign, fixtures)
        other_session = foreign.get(CURRENT).json()["current"]["sessions"][0]
        assert record(foreign, workout(other["plan_version_id"], other_session)).status_code == 201
    assert record(signed_in, workout(other["plan_version_id"], other_session)).status_code == 404
    assert record(signed_in, workout(own["plan_version_id"], other_session)).status_code == 404
    own_listing = signed_in.get(SESSIONS).json()
    assert {row["plan_version_id"] for row in own_listing["items"]} == {own["plan_version_id"]}
    journal = signed_in.get(WORKOUTS).json()
    assert journal["items"] == [] and journal["has_more"] is False

    for submitted, status in (
        (result_for(other_session["positions"][0]), 404),
        (result_for(second["positions"][0]), 422),
        ({"item_id": str(uuid4()), "completed_sets": 1, "reps": 8}, 404),
    ):
        response = record(signed_in, body | {"results": [submitted]})
        assert response.status_code == status, response.text
        assert response.json()["error"]["code"] == ("NOT_FOUND" if status == 404 else "INVALID_INPUT")


def test_rejects_invalid_results_and_timestamps(signed_in, fixtures):
    version = published(signed_in, fixtures)
    session = signed_in.get(CURRENT).json()["current"]["sessions"][0]
    body = workout(version["plan_version_id"], session)
    result = body["results"][0]
    wrong_type = {"reps": 8, "duration_seconds": None} if result["reps"] is None else {
        "reps": None, "duration_seconds": 25,
    }
    for change in (
        {"results": [result, result]},
        {"results": [result | wrong_type]},
        {"results": []},
        {"results": [result | {"completed_sets": 0}]},
        {"started_at": "2000-01-01T10:00:00+00:00"},
        {"started_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
        {"started_at": datetime.now().isoformat()},
        {"started_at": str(datetime.now(timezone.utc).timestamp())},
        {"rpe": True},
        {"high_fatigue": 0},
        {"client_id": str(uuid4())},
    ):
        rejected = record(signed_in, body | change)
        assert rejected.status_code == 422, (change, rejected.text)
        assert rejected.json()["error"]["code"] == "INVALID_INPUT"
    journal = signed_in.get(WORKOUTS).json()
    assert journal["items"] == [] and journal["has_more"] is False


def test_replays_concurrent_workout_and_pages_history_by_fact_time(signed_in, fixtures):
    version = published(signed_in, fixtures)
    session = signed_in.get(CURRENT).json()["current"]["sessions"][0]
    earlier = workout(version["plan_version_id"], session)
    later = workout(version["plan_version_id"], session) | {"high_fatigue": False, "rpe": None}

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: record(signed_in, later), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 201]
    saved = responses[0].json()
    assert responses[1].json() == saved
    assert saved["high_fatigue"] is False
    assert saved["rpe"] is None

    offset = timezone(timedelta(hours=7))
    equivalent = datetime.fromisoformat(later["started_at"]).astimezone(offset).isoformat()
    retry = record(signed_in, later | {"started_at": equivalent})
    assert retry.status_code == 200, retry.text
    assert retry.json()["workout_id"] == saved["workout_id"]
    changed = later | {"results": [later["results"][0] | {"completed_sets": 1}]}
    conflict = record(signed_in, changed)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    second = record(signed_in, earlier, key="older-fact")
    assert second.status_code == 201, second.text
    tied = record(signed_in, later, key="same-time")
    assert tied.status_code == 201, tied.text
    expected = sorted([saved, tied.json()], key=lambda row: row["workout_id"], reverse=True) + [second.json()]
    for offset, row in enumerate(expected):
        page = signed_in.get(WORKOUTS, params={"limit": 1, "offset": offset}).json()
        assert page["items"] == [row] and page["has_more"] == (offset < 2)


def test_workout_routes_require_client_session_and_bound_page_size(signed_in):
    with httpx.Client(base_url=signed_in.base_url) as anonymous:
        for path in (SESSIONS, WORKOUTS):
            assert anonymous.get(path).status_code == 401
        log_in(anonymous, seed_account("staff"))
        for path in (SESSIONS, WORKOUTS):
            assert anonymous.get(path).status_code == 403
    for path in (SESSIONS, WORKOUTS):
        for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
            assert signed_in.get(path, params=params).status_code == 422
