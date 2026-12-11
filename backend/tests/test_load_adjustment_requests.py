import os
from datetime import datetime, timedelta, timezone
from subprocess import CalledProcessError
from uuid import uuid4

import httpx
import pytest

from backend.tests.publication_helpers import sql
from backend.tests.test_current_plan import PATH as CURRENT, published
from backend.tests.test_plan_requests import PATH, compose
from backend.tests.test_staff_reviews import log_in, seed_account
from backend.tests.test_workout_journal import WORKOUTS, record, workout


def run_in_training(script, *args):
    try:
        compose("exec", "-T", "training", "python", "-c", script, *args)
    except CalledProcessError as error:
        pytest.fail(error.stderr.strip(), pytrace=False)


def recorded(web, fixtures, *, rpe=8, high_fatigue=None):
    journal = web.get(WORKOUTS)
    assert journal.status_code == 200, journal.text
    enabled = journal.json().get("load_adjustment_enabled")
    if not enabled and os.environ.get("LOAD_ADJUSTMENT_POLICY") != "demo":
        pytest.skip("Set LOAD_ADJUSTMENT_POLICY=demo to exercise the opt-in API")
    assert enabled is True
    published(web, fixtures)
    plan = web.get(CURRENT).json()["current"]
    body = workout(plan["plan_version_id"], plan["sessions"][0]) | {"rpe": rpe, "high_fatigue": high_fatigue}
    response = record(web, body)
    assert response.status_code == 201, response.text
    return plan, body, response.json()


def propose(web, saved, key="load-draft", **overrides):
    return web.post(PATH, headers={"Idempotency-Key": key}, json={
        "mode": "adjust_load", "base_plan_version_id": saved["plan_version_id"],
        "workout_id": saved["workout_id"],
    } | overrides)


def test_proposal_adjusts_only_the_logged_item_and_replays_immutable_snapshot(signed_in, fixtures):
    plan, body, saved = recorded(signed_in, fixtures)
    response = propose(signed_in, saved)
    assert response.status_code == 201, response.text
    result = response.json()
    snapshot, = result["options"]
    assert result["status"] == "options_ready" and result["review"] is None
    assert result["base_plan_version_id"] == plan["plan_version_id"]
    assert result["input_versions"]
    item = plan["sessions"][0]["positions"][0]
    before = item["prescription"]
    kind = "duration_seconds" if before["kind"] == "timed" else "reps"
    after = before | {kind: before[kind] * 4 // 5}
    assert result["load_adjustment"] == {
        "policy_version": "demo-1", "workout_id": saved["workout_id"], "base_version_no": plan["version_no"],
        "started_at": saved["started_at"], "rpe": 8, "high_fatigue": None,
        "reason_codes": ["HIGH_RPE"], "changes": [{
            "item_id": item["item_id"], "exercise_iri": item["exercise_iri"], "display_name": item["display_name"],
            "before": before, "after": after,
        }],
    }
    for i, session in enumerate(plan["sessions"]):
        for j, position in enumerate(session["positions"]):
            option = snapshot["sessions"][i]["positions"][j]
            assert option["exercise_iri"] == position["exercise_iri"]
            assert option["prescription"] == (after if (i, j) == (0, 0) else position["prescription"])
    newer = record(signed_in, body | {"started_at": datetime.now(timezone.utc).isoformat()}, key="fresh-workout")
    assert newer.status_code == 201, newer.text
    assert signed_in.get(f"{PATH}/{result['request_id']}").json() == result
    replay = propose(signed_in, saved)
    assert replay.status_code == 200 and replay.json() == result
    stale = propose(signed_in, saved, key="new-calculation")
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_OPTIONS"
    conflict = propose(signed_in, newer.json())
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


@pytest.mark.parametrize(("rpe", "high_fatigue", "status", "reasons"), [
    (7, False, "no_options", ["NO_LOAD_SIGNAL"]),
    (None, None, "needs_info", ["LOAD_SIGNALS_UNKNOWN"]),
    (7, True, "options_ready", ["HIGH_FATIGUE"]),
])
def test_distinguishes_signal_outcomes(signed_in, fixtures, rpe, high_fatigue, status, reasons):
    _, _, saved = recorded(signed_in, fixtures, rpe=rpe, high_fatigue=high_fatigue)
    response = propose(signed_in, saved)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == status
    assert result["load_adjustment"]["reason_codes"] == reasons
    assert bool(result["options"]) == bool(result["load_adjustment"]["changes"]) == (status == "options_ready")
    assert result["review"] is None


def test_old_workout_and_no_adjustable_load(signed_in, fixtures):
    _, body, saved = recorded(signed_in, fixtures)
    workout_id = saved["workout_id"]
    item_id = body["results"][0]["item_id"]
    sql(f"UPDATE workout_sessions SET started_at = now() - interval '8 days' WHERE id = '{workout_id}'")
    old = propose(signed_in, saved).json()
    assert old["status"] == "no_options"
    assert old["load_adjustment"]["reason_codes"] == ["WORKOUT_TOO_OLD"]
    sql("UPDATE plan_items SET prescription = prescription || jsonb_build_object("
        "CASE WHEN prescription->>'kind' = 'timed' THEN 'duration_seconds' ELSE 'reps' END, 1) "
        f"WHERE id = '{item_id}'")
    response = record(signed_in, body | {"started_at": datetime.now(timezone.utc).isoformat()}, key="new-workout")
    assert response.status_code == 201, response.text
    unchanged = propose(signed_in, response.json(), key="at-minimum").json()
    assert unchanged["status"] == "no_options"
    assert unchanged["load_adjustment"]["reason_codes"] == ["HIGH_RPE", "NO_ADJUSTABLE_LOAD"]


def test_uses_latest_started_at_then_id_excluding_late_older_workouts(signed_in, fixtures):
    _, body, saved = recorded(signed_in, fixtures)
    started_at = datetime.fromisoformat(saved["started_at"])
    earlier = started_at - timedelta(seconds=2)
    version_id = saved["plan_version_id"]
    sql(f"UPDATE plan_versions SET published_at = now() - interval '1 minute' WHERE id = '{version_id}'")
    late = record(signed_in, body | {"started_at": earlier.isoformat()}, key="older-workout")
    assert late.status_code == 201, late.text
    tied = record(signed_in, body, key="equal-time")
    assert tied.status_code == 201, tied.text
    latest, other = sorted([saved, tied.json()], key=lambda row: row["workout_id"], reverse=True)
    assert propose(signed_in, late.json()).json()["error"]["code"] == "STALE_OPTIONS"
    assert propose(signed_in, other).json()["error"]["code"] == "STALE_OPTIONS"
    assert propose(signed_in, latest).status_code == 201


def test_does_not_expose_foreign_ids_and_checks_mode_fields(signed_in, fixtures):
    _, _, saved = recorded(signed_in, fixtures)
    with httpx.Client(base_url=signed_in.base_url) as foreign:
        log_in(foreign, seed_account("client"))
        _, _, other = recorded(foreign, fixtures)
        assert propose(foreign, saved).status_code == 404
    assert propose(signed_in, saved, workout_id=other["workout_id"]).status_code == 404
    assert propose(signed_in, saved, base_plan_version_id=other["plan_version_id"]).status_code == 404
    for overrides in ({"workout_id": None}, {"item_id": str(uuid4())}, {"mode": "new_plan"}):
        invalid = propose(signed_in, saved, **overrides)
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "MODE_FIELDS_INVALID"


def test_policy_is_disabled_when_unset_or_unknown():
    script = """
import os
from uuid import uuid4
from starlette.testclient import TestClient
from backend.training.clients import check_session
from backend.training.main import app

app.dependency_overrides[check_session] = uuid4
with TestClient(app) as client:
    for policy, source in ((None, 'synthetic'), ('', 'synthetic'), ('production', 'synthetic'),
                           ('demo', None), ('demo', 'owl_v2_2')):
        for name, value in (('LOAD_ADJUSTMENT_POLICY', policy), ('PLAN_CATALOG_SOURCE', source)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        journal = client.get('/api/v1/workouts')
        assert journal.status_code == 200 and not journal.json().get('load_adjustment_enabled'), journal.text
        proposal = client.post('/api/v1/plans/requests', headers={'Idempotency-Key': 'disabled'}, json={
            'mode': 'adjust_load', 'base_plan_version_id': str(uuid4()), 'workout_id': str(uuid4()),
        })
        assert proposal.status_code == 409, proposal.text
        assert proposal.json()['error']['code'] == 'LOAD_ADJUSTMENT_DISABLED', proposal.text
"""
    run_in_training(script)


def test_generation_replays_peer_before_reading_a_superseded_base(signed_in, fixtures):
    _, _, saved = recorded(signed_in, fixtures)
    workout_id = saved["workout_id"]
    actor = sql(f"SELECT client_id FROM workout_sessions WHERE id='{workout_id}'")[0]["client_id"]
    script = """
import sys
from unittest.mock import patch
from uuid import UUID
from starlette.testclient import TestClient
from backend.training import plan_requests
from backend.training.clients import check_session
from backend.training.main import app

actor, version_id, workout_id = sys.argv[1:]
app.dependency_overrides[check_session] = lambda: UUID(actor)
path = '/api/v1/plans/requests'
payload = {'mode': 'adjust_load', 'base_plan_version_id': version_id, 'workout_id': workout_id}
headers = {'Idempotency-Key': 'generation-interleaving'}
replay = plan_requests.replay
winner = None

with TestClient(app) as client:
    def peer_after_replay(*args):
        global winner
        result = replay(*args)
        if winner is None:
            assert result is None
            with patch.object(plan_requests, 'replay', replay):
                drafted = client.post(path, json=payload, headers=headers)
                assert drafted.status_code == 201, drafted.text
                draft = drafted.json()
                response = client.post(f"{path}/{draft['request_id']}/confirm", json={
                    'base_plan_version_id': version_id, 'option_id': draft['options'][0]['option_id'],
                }, headers={'Idempotency-Key': 'peer-confirm'})
                assert response.status_code == 201, response.text
                winner = draft['request_id']
        return result

    with patch.object(plan_requests, 'replay', peer_after_replay):
        response = client.post(path, json=payload, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()['request_id'] == winner
        assert response.json()['confirmation']['version_status'] == 'active'
"""
    run_in_training(script, actor, saved["plan_version_id"], workout_id)
