import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from subprocess import CalledProcessError
from threading import Barrier
from uuid import uuid4

import httpx
import pytest

from backend.common import COOKIE
from backend.tests.publication_helpers import sql
from backend.tests.test_current_plan import published
from backend.tests.test_plan_requests import compose
from backend.tests.test_staff_reviews import log_in, seed_account


VISITED_AT = "2024-12-01T10:00:00+07:00"
WORKOUTS = "/api/v1/workouts"


def visits_path(client_id):
    return f"/api/v1/staff/training/clients/{client_id}/visits"


def confirm_visit(web, client_id, key="confirm-visit", visited_at=VISITED_AT):
    return web.post(visits_path(client_id), headers={"Idempotency-Key": key}, json={"visited_at": visited_at})


@pytest.fixture
def visit_setup():
    client_id = seed_account("client")
    staff_id = seed_account("staff", client_id)
    with httpx.Client(base_url=os.environ.get("TEST_ORIGIN", "http://127.0.0.1:5186"), timeout=10) as staff:
        log_in(staff, staff_id)
        yield client_id, staff_id, staff


def concurrent_visits(staff, client_ids):
    ready = Barrier(len(client_ids), timeout=10)

    def submit(client_id):
        ready.wait()
        return confirm_visit(staff, client_id)

    with ThreadPoolExecutor(max_workers=len(client_ids)) as workers:
        return list(workers.map(submit, client_ids))


def run_training_probe(monkeypatch, staff, client_id, script):
    with monkeypatch.context() as environment:
        environment.setenv("CONFIRMED_VISIT_TEST_SESSION", staff.cookies[COOKIE])
        try:
            compose("exec", "-T", "-e", "CONFIRMED_VISIT_TEST_SESSION", "training",
                    "python", "-c", script, visits_path(client_id), VISITED_AT)
        except CalledProcessError as error:
            pytest.fail(error.stderr)


def test_visit_creates_one_event_on_concurrent_replay(visit_setup):
    client_id, staff_id, staff = visit_setup
    responses = concurrent_visits(staff, [client_id, client_id])
    assert sorted(response.status_code for response in responses) == [200, 201], [r.text for r in responses]
    saved = responses[0].json()
    assert responses[1].json() == saved
    assert set(saved) == {"visit_id", "client_id", "visited_at", "recorded_at"}
    assert saved["client_id"] == client_id
    occurrence = datetime(2024, 12, 1, 3, tzinfo=timezone.utc)
    assert datetime.fromisoformat(saved["visited_at"]) == occurrence
    assert datetime.fromisoformat(saved["recorded_at"]) > occurrence

    visits = sql(f"select id, staff_id from visits where client_id = '{client_id}'")
    events = sql(f"""select id, event_type, payload
        from outbox_events where payload->>'client_id' = '{client_id}'""")
    assert len(visits) == len(events) == 1
    assert visits == [{"id": saved["visit_id"], "staff_id": staff_id}]
    event = events[0]
    assert event["event_type"] == "visit.confirmed"
    assert event["payload"] == {
        "event_id": event["id"], "client_id": client_id, "visit_id": saved["visit_id"],
        "occurred_at": event["payload"]["occurred_at"],
    }
    assert datetime.fromisoformat(event["payload"]["occurred_at"]) == occurrence


def test_visit_replay_normalizes_time_and_rejects_changed_occurrence(visit_setup):
    client_id, _, staff = visit_setup
    original = confirm_visit(staff, client_id)
    assert original.status_code == 201, original.text
    replay = confirm_visit(staff, client_id, visited_at="2024-12-01T03:00:00Z")
    assert replay.status_code == 200 and replay.json() == original.json()
    changed = confirm_visit(staff, client_id, visited_at="2024-12-01T03:01:00Z")
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_visit_key_is_scoped_to_staff_operation_across_clients(visit_setup):
    client_id, staff_id, staff = visit_setup
    second_client_id = seed_account("client")
    script = """
import sys
from uuid import UUID
from backend.clients.auth import StaffClientAccess
from backend.clients.db import Session
staff_id, client_id = map(UUID, sys.argv[1:])
with Session.begin() as db:
    db.add(StaffClientAccess(staff_id=staff_id, client_id=client_id))
"""
    compose("exec", "-T", "clients", "python", "-c", script, staff_id, second_client_id)
    responses = concurrent_visits(staff, [client_id, second_client_id])
    assert sorted(response.status_code for response in responses) == [201, 409], [r.text for r in responses]
    accepted, rejected = sorted(responses, key=lambda response: response.status_code)
    assert rejected.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert sql(f"select client_id from visits where staff_id = '{staff_id}'") == [
        {"client_id": accepted.json()["client_id"]},
    ]


def test_visit_replay_requires_active_client_access(visit_setup):
    client_id, staff_id, staff = visit_setup
    saved = confirm_visit(staff, client_id)
    assert saved.status_code == 201, saved.text
    script = """
import sys
from uuid import UUID
from backend.clients.auth import StaffClientAccess
from backend.clients.db import Session
with Session.begin() as db:
    db.delete(db.get(StaffClientAccess, tuple(map(UUID, sys.argv[1:]))))
"""
    compose("exec", "-T", "clients", "python", "-c", script, staff_id, client_id)
    replay = confirm_visit(staff, client_id)
    missing = confirm_visit(staff, str(uuid4()))
    assert replay.status_code == missing.status_code == 404
    assert replay.json() == missing.json()
    assert staff.get(visits_path(client_id)).status_code == 404


def test_visits_require_a_staff_session(signed_in):
    client_id = str(uuid4())
    with httpx.Client(base_url=signed_in.base_url, timeout=10) as anonymous:
        assert anonymous.get(visits_path(client_id)).status_code == 401
        assert confirm_visit(anonymous, client_id).status_code == 401
    assert signed_in.get(visits_path(client_id)).status_code == 403
    response = confirm_visit(signed_in, client_id)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_visit_reports_unavailable_clients(visit_setup, monkeypatch):
    client_id, _, staff = visit_setup
    script = """
import os
import sys
from unittest.mock import patch
import httpx
from starlette.testclient import TestClient
from backend.common import COOKIE
from backend.training.main import app
with TestClient(app) as web:
    web.cookies.set(COOKIE, os.environ["CONFIRMED_VISIT_TEST_SESSION"])
    with patch("backend.training.clients.httpx.get", side_effect=httpx.ConnectError("Clients unavailable")):
        listed = web.get(sys.argv[1])
        created = web.post(sys.argv[1], headers={"Idempotency-Key": "failed-attempt"},
                           json={"visited_at": sys.argv[2]})
        for response in (listed, created):
            assert response.status_code == 503, response.text
            assert response.json()["error"]["code"] == "PROFILE_SERVICE_UNAVAILABLE"
"""
    run_training_probe(monkeypatch, staff, client_id, script)


def test_event_insert_failure_rolls_back_visit_and_operation_key(visit_setup, monkeypatch):
    client_id, staff_id, staff = visit_setup
    script = """
import os
import sys
from sqlalchemy import event
from starlette.testclient import TestClient
from backend.common import COOKIE
from backend.training.db import engine
from backend.training.main import app

attempts = []
@event.listens_for(engine(), "before_cursor_execute", retval=True)
def fail_event_insert(_connection, _cursor, statement, parameters, _context, _executemany):
    if statement.startswith("INSERT INTO outbox_events"):
        attempts.append(statement)
        return "SELECT 1 / 0", {}
    return statement, parameters

with TestClient(app, raise_server_exceptions=False) as web:
    web.cookies.set(COOKIE, os.environ["CONFIRMED_VISIT_TEST_SESSION"])
    result = web.post(sys.argv[1], headers={"Idempotency-Key": "confirm-visit"}, json={"visited_at": sys.argv[2]})
    assert result.status_code == 500, result.text
    assert len(attempts) == 1
"""
    run_training_probe(monkeypatch, staff, client_id, script)
    assert sql(f"select id from visits where staff_id = '{staff_id}'") == []
    assert sql(f"select id from outbox_events where payload->>'client_id' = '{client_id}'") == []
    assert sql(f"select key from plan_operation_keys where actor_id = '{staff_id}' and operation_scope = 'confirm_visit'") == []
    retry = confirm_visit(staff, client_id)
    assert retry.status_code == 201, retry.text


def test_visit_history_is_paginated_by_fact_and_last_visit_spans_pages(visit_setup):
    client_id, _, staff = visit_setup
    path = visits_path(client_id)
    empty = staff.get(path)
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"items": [], "has_more": False, "last_visited_at": None}

    same_time = [confirm_visit(staff, client_id, key) for key in ("first", "second")]
    earlier = confirm_visit(staff, client_id, "earlier", "2024-11-01T09:00:00+07:00")
    for response in [*same_time, earlier]:
        assert response.status_code == 201, response.text

    expected = sorted((response.json() for response in same_time), key=lambda row: row["visit_id"], reverse=True)
    latest = same_time[0].json()["visited_at"]
    for offset, items, has_more in [
        (0, expected[:1], True), (1, expected[1:], True), (2, [earlier.json()], False), (3, [], False),
    ]:
        page = staff.get(path, params={"limit": 1, "offset": offset})
        assert page.status_code == 200, page.text
        assert page.json() == {"items": items, "has_more": has_more, "last_visited_at": latest}


@pytest.mark.parametrize("visited_at", [
    "2024-12-01T10:00:00",
    "2024-12-01T10:00:00+0700",
    1733022000,
    (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
])
def test_visit_rejects_missing_offset_and_future_or_non_rfc3339_values(visit_setup, visited_at):
    client_id, _, staff = visit_setup
    response = confirm_visit(staff, client_id, visited_at=visited_at)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "INVALID_INPUT"


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": ""}, {"Idempotency-Key": "x" * 129}])
def test_visit_requires_a_bounded_operation_key(visit_setup, headers):
    client_id, _, staff = visit_setup
    response = staff.post(visits_path(client_id), headers=headers, json={"visited_at": VISITED_AT})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "INVALID_INPUT"


def test_workout_does_not_create_a_visit_or_outbox_event(signed_in, fixtures):
    plan = published(signed_in, fixtures)
    client_id = sql(f"select client_id from plans where id = '{plan['plan_id']}'")[0]["client_id"]
    sessions = signed_in.get(f"{WORKOUTS}/plan-sessions")
    assert sessions.status_code == 200, sessions.text
    session = sessions.json()["items"][0]
    position = session["positions"][0]
    timed = position["prescription"]["kind"] == "timed"
    saved = signed_in.post(WORKOUTS, headers={"Idempotency-Key": "record-workout"}, json={
        "plan_version_id": session["plan_version_id"],
        "plan_session_id": session["plan_session_id"],
        "started_at": datetime.now(timezone.utc).isoformat(),
        "rpe": 8,
        "high_fatigue": None,
        "results": [{
            "item_id": position["item_id"], "completed_sets": 1,
            "reps": None if timed else 8, "duration_seconds": 30 if timed else None,
        }],
    })
    assert saved.status_code == 201, saved.text
    assert sql(f"select id from visits where client_id = '{client_id}'") == []
    assert sql(f"select id from outbox_events where payload->>'client_id' = '{client_id}'") == []
