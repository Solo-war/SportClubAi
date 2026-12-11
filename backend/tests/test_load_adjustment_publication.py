import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from backend.tests.publication_helpers import replace_catalog, sql
from backend.tests.test_current_plan import PATH as CURRENT
from backend.tests.test_load_adjustment_requests import propose, recorded, run_in_training
from backend.tests.test_plan_requests import PATH, complete
from backend.tests.test_workout_journal import WORKOUTS


def proposal(client, saved, key="load-draft"):
    response = propose(client, saved, key)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "options_ready", result
    return result


def confirm(client, draft, key="load-confirm", **overrides):
    return client.post(f"{PATH}/{draft['request_id']}/confirm", headers={"Idempotency-Key": key}, json={
        "option_id": draft["options"][0]["option_id"], "base_plan_version_id": draft["base_plan_version_id"],
    } | overrides)


@pytest.mark.parametrize("same_request", [True, False])
def test_concurrent_confirmations_advance_plan_once(signed_in, fixtures, same_request):
    plan, _, saved = recorded(signed_in, fixtures)
    first = proposal(signed_in, saved)
    second = first if same_request else proposal(signed_in, saved, "other-draft")
    with ThreadPoolExecutor(max_workers=2) as pool:
        submitted = [pool.submit(confirm, signed_in, draft, key) for draft, key in (
            (first, "first-confirm"), (second, "second-confirm"),
        )]
        responses = [future.result() for future in submitted]
    assert sorted(response.status_code for response in responses) == ([200, 201] if same_request else [201, 409]), [
        response.text for response in responses
    ]
    winner = next(response for response in responses if response.status_code == 201)
    loser = next(response for response in responses if response is not winner)
    if same_request:
        assert loser.status_code == 200 and loser.json() == winner.json()
    else:
        assert loser.status_code == 409 and loser.json()["error"]["code"] == "STALE_OPTIONS"

    draft, key = (first, "first-confirm") if winner is responses[0] else (second, "second-confirm")
    replay = confirm(signed_in, draft, key)
    assert replay.status_code == 200 and replay.json() == winner.json()
    assert confirm(signed_in, draft, key, base_plan_version_id=str(uuid4())).json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert propose(signed_in, saved, "new-after-confirm").json()["error"]["code"] == "STALE_OPTIONS"
    current = signed_in.get(CURRENT).json()["current"]
    assert (current["plan_id"], current["plan_version_id"], current["version_no"], current["execution_allowed"]) == (
        plan["plan_id"], winner.json()["plan_version_id"], 2, True,
    )
    assert signed_in.get(WORKOUTS).json()["items"] == [saved]
    assert sql(f"SELECT version_no, status, previous_version_id FROM plan_versions WHERE plan_id='{plan['plan_id']}' "
               "ORDER BY version_no") == [
        {"version_no": 1, "status": "superseded", "previous_version_id": None},
        {"version_no": 2, "status": "active", "previous_version_id": plan["plan_version_id"]},
    ]
    assert sql(f"SELECT prescription FROM plan_items WHERE id='{plan['sessions'][0]['positions'][0]['item_id']}'") == [
        {"prescription": plan["sessions"][0]["positions"][0]["prescription"]},
    ]


def test_confirm_rejects_foreign_option_and_requires_base(signed_in, fixtures):
    _, _, saved = recorded(signed_in, fixtures)
    draft = proposal(signed_in, saved)
    other = proposal(signed_in, saved, "other-draft")
    invalid = confirm(signed_in, draft, option_id=other["options"][0]["option_id"])
    assert invalid.status_code == 404
    assert confirm(signed_in, draft, base_plan_version_id=None).status_code == 422
    assert confirm(signed_in, draft).status_code == 201


def test_paused_base_cannot_be_adjusted(signed_in, fixtures):
    plan, _, saved = recorded(signed_in, fixtures)
    draft = proposal(signed_in, saved)
    sql(f"UPDATE plan_versions SET status='paused' WHERE id='{plan['plan_version_id']}'")
    for rejected in (propose(signed_in, saved, "new-while-paused"), confirm(signed_in, draft)):
        assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "STALE_OPTIONS", rejected.text
    current = signed_in.get(CURRENT).json()["current"]
    assert current["plan_version_id"] == plan["plan_version_id"] and current["version_status"] == "paused"


def test_confirm_rejects_changed_profile_or_catalog_and_checks_unchanged_sessions(signed_in, fixtures):
    plan, _, saved = recorded(signed_in, fixtures)
    draft = proposal(signed_in, saved)
    complete(signed_in, fixtures, available_weekdays=[plan["sessions"][0]["weekday"], 7])
    stale = confirm(signed_in, draft)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_OPTIONS"
    invalid = propose(signed_in, saved, "conflicting-schedule").json()
    assert invalid["status"] == "no_options" and "INVALID_SCHEDULE" in invalid["load_adjustment"]["reason_codes"]

    complete(signed_in, fixtures)
    new_draft = proposal(signed_in, saved, "updated-profile")
    replace_catalog(fixtures | {"synthetic_catalog": fixtures["synthetic_catalog"] | {"catalog_version": "new-version"}})
    try:
        stale = confirm(signed_in, new_draft)
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_OPTIONS"
    finally:
        replace_catalog(fixtures)
    assert confirm(signed_in, new_draft).status_code == 201


@pytest.mark.parametrize("check", ["catalog_source", "profile_revision", "incomplete_profile"])
def test_proposal_and_confirmation_recheck_external_inputs(signed_in, fixtures, check):
    plan, _, saved = recorded(signed_in, fixtures)
    draft = proposal(signed_in, saved)
    script = """
import sys
from unittest.mock import patch
from uuid import UUID, uuid4
from starlette.testclient import TestClient
from backend.training import validation
from backend.training.clients import check_session
from backend.training.db import Session
from backend.training.main import app
from backend.training.models import PlanRequest

check, request_id, option_id, base_id, workout_id = sys.argv[1:]
with Session() as db:
    actor = db.get(PlanRequest, UUID(request_id)).client_id
app.dependency_overrides[check_session] = lambda: actor

evaluate = validation.evaluate_candidates
fetch = validation.fetch_plan_context
context = fetch(actor)
changed = False
if check == 'profile_revision':
    updated = context.model_copy(update={'context_version': uuid4(), 'profile_version': uuid4()})
else:
    updated = context.model_copy(update={'readiness': 'incomplete'})

def evaluate_during_update(*args):
    global changed
    evaluated = evaluate(*args)
    changed = True
    if check == 'catalog_source':
        return evaluated.model_copy(update={'source': 'owl_v2_2'})
    return evaluated

def fetch_updated(actor):
    return updated if changed else context

with TestClient(app) as client:
    path = '/api/v1/plans/requests'
    operations = [
        (path, {'mode': 'adjust_load', 'base_plan_version_id': base_id, 'workout_id': workout_id}),
        (f'{path}/{request_id}/confirm', {'option_id': option_id, 'base_plan_version_id': base_id}),
    ]
    expected = 'LOAD_ADJUSTMENT_DISABLED' if check == 'catalog_source' else 'STALE_OPTIONS'
    for target, payload in operations:
        changed = False
        with patch.object(validation, 'evaluate_candidates', evaluate_during_update), \\
                patch.object(validation, 'fetch_plan_context', fetch_updated):
            response = client.post(target, json=payload, headers={'Idempotency-Key': 'external-change'})
        assert response.status_code == 409, response.text
        assert response.json()['error']['code'] == expected, response.text
"""
    run_in_training(script, check, draft["request_id"],
                    draft["options"][0]["option_id"], draft["base_plan_version_id"], saved["workout_id"])
    assert signed_in.get(CURRENT).json()["current"]["plan_version_id"] == plan["plan_version_id"]
    assert propose(signed_in, saved, "external-change").status_code == 201
    assert confirm(signed_in, draft, "external-change").status_code == 201


@pytest.mark.parametrize("interruption", ["workout", "catalog", "rollback"])
def test_confirmation_rechecks_basis_after_input_and_keeps_failed_key_available(signed_in, fixtures, interruption):
    plan, body, saved = recorded(signed_in, fixtures)
    draft = proposal(signed_in, saved)
    next_workout = body | {"started_at": datetime.now(timezone.utc).isoformat(), "rpe": 7}
    script = """
import json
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

interruption, request_id, option_id, base_id, workout = sys.argv[1:]
with Session() as db:
    actor = db.get(PlanRequest, UUID(request_id)).client_id
app.dependency_overrides[check_session] = lambda: actor

load = publication.load_validation_inputs
persist = publication.persist_version
with TestClient(app) as client:
    def interrupt_input(*args):
        if interruption == 'catalog':
            raise ApiError(503, 'CATALOG_UNAVAILABLE', 'Injected catalog failure')
        inputs = load(*args)
        recorded = client.post('/api/v1/workouts', json=json.loads(workout), headers={'Idempotency-Key': 'arrived-during-load'})
        assert recorded.status_code == 201, recorded.text
        return inputs

    def interrupt_persist(*args):
        persist(*args)
        raise ApiError(503, 'CHECK_UNAVAILABLE', 'Injected failure before commit')

    hook, implementation = ('persist_version', interrupt_persist) if interruption == 'rollback' else (
        'load_validation_inputs', interrupt_input,
    )
    with patch.object(publication, hook, implementation):
        response = client.post(f'/api/v1/plans/requests/{request_id}/confirm',
            json={'option_id': option_id, 'base_plan_version_id': base_id}, headers={'Idempotency-Key': 'load-confirm'})
        assert response.status_code == (409 if interruption == 'workout' else 503), response.text
        assert response.json()['error']['code'] == {
            'workout': 'STALE_OPTIONS', 'catalog': 'CATALOG_UNAVAILABLE', 'rollback': 'CHECK_UNAVAILABLE',
        }[interruption], response.text
"""
    run_in_training(script, interruption, draft["request_id"],
                    draft["options"][0]["option_id"], draft["base_plan_version_id"], json.dumps(next_workout))
    assert signed_in.get(f"{PATH}/{draft['request_id']}").json()["confirmation"] is None
    assert signed_in.get(CURRENT).json()["current"]["plan_version_id"] == plan["plan_version_id"]
    assert sql(f"SELECT count(*) AS count FROM plan_versions WHERE plan_id='{plan['plan_id']}'") == [{"count": 1}]
    assert sql("SELECT count(*) AS count FROM plan_operation_keys WHERE operation_scope='confirm' "
               f"AND key='load-confirm' AND actor_id=(SELECT client_id FROM plans WHERE id='{plan['plan_id']}')") == [{"count": 0}]
    if interruption != "workout":
        assert confirm(signed_in, draft).status_code == 201
