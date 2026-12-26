from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
import subprocess
import time
from uuid import uuid4

import httpx
import pytest

from backend.training.mamdani import evaluate_mamdani


pytestmark = pytest.mark.skipif(
    not os.environ.get("MAILPIT_ORIGIN"),
    reason="Live retention intelligence tests require MAILPIT_ORIGIN",
)

QUEUES_WAIT_SECONDS = 15.0


def _project() -> str:
    return os.environ.get("TEST_COMPOSE_PROJECT", "sportclubai-engagement-test")


def _origin() -> str:
    return os.environ.get("TEST_ORIGIN", "http://127.0.0.1:5194").rstrip("/")


def _demo_password() -> str:
    return os.environ.get("DEMO_PASSWORD", "demo123")


def _compose(*args: str, env: dict[str, str] | None = None) -> str:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    result = subprocess.run(
        ["docker", "compose", "-p", _project(), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=merged_env,
    )
    return result.stdout.strip()


def _wait_until(predicate, *, timeout: float = QUEUES_WAIT_SECONDS, interval: float = 0.25, desc: str):
    deadline = time.monotonic() + timeout
    last_value = None
    while time.monotonic() < deadline:
        last_value = predicate()
        if last_value:
            return last_value
        time.sleep(interval)
    raise AssertionError(f"Timed out after {timeout}s waiting for: {desc} (last={last_value!r})")


def _seed_actors() -> dict[str, str]:
    client_id = str(uuid4())
    staff_id = str(uuid4())
    outsider_id = str(uuid4())
    script = """
import os
import secrets
import sys
from uuid import UUID
from backend.clients.auth import Client, StaffClientAccess, password_hash
from backend.clients.db import Session

client_id, staff_id, outsider_id = map(UUID, sys.argv[1:])
password = os.environ["DEMO_PASSWORD"]
with Session.begin() as db:
    for actor_id, role in [(client_id, "client"), (staff_id, "staff"), (outsider_id, "staff")]:
        salt = secrets.token_hex(16)
        digest = password_hash(password, salt)
        db.add(Client(id=actor_id, username=str(actor_id), role=role, password_hash=f"{salt}:{digest}"))
    db.flush()
    db.add(StaffClientAccess(staff_id=staff_id, client_id=client_id))
"""
    _compose(
        "exec", "-T", "-e", f"DEMO_PASSWORD={_demo_password()}",
        "clients", "python", "-c", script,
        client_id, staff_id, outsider_id,
    )
    return {"client": client_id, "staff": staff_id, "outsider": outsider_id}


@contextmanager
def _login_client(username: str):
    with httpx.Client(base_url=_origin(), timeout=10.0) as web:
        resp = web.post("/api/v1/auth/login", json={"username": username, "password": _demo_password()})
        assert resp.status_code == 200, resp.text
        yield web


def _confirm_visit(staff_web: httpx.Client, client_id: str, visited_at: datetime) -> dict:
    resp = staff_web.post(
        f"/api/v1/staff/training/clients/{client_id}/visits",
        headers={"Idempotency-Key": f"visit-{uuid4().hex}"},
        json={"visited_at": visited_at.isoformat()},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _training_outbox_rows(client_id: str) -> list[dict]:
    script = """
import json
import sys
from sqlalchemy import text
from backend.training.db import Session

with Session() as db:
    rows = db.execute(
        text(
            "SELECT id, visit_id, event_type, delivered_at, attempt_count, last_error "
            "FROM outbox_events WHERE payload->>'client_id' = :cid ORDER BY created_at ASC"
        ),
        {"cid": sys.argv[1]},
    ).mappings().all()
    print(json.dumps([dict(r) for r in rows], default=str))
"""
    return json.loads(_compose("exec", "-T", "training", "python", "-c", script, client_id))


def _wait_for_outbox_delivery(client_id: str, expected_count: int) -> list[dict]:
    def _done():
        rows = _training_outbox_rows(client_id)
        if len(rows) >= expected_count and all(row["delivered_at"] is not None for row in rows[:expected_count]):
            return rows
        return None

    return _wait_until(_done, desc=f"delivery of {expected_count} outbox event(s) for {client_id}")


def _staff_client_row(staff_web: httpx.Client, client_id: str) -> dict | None:
    resp = staff_web.get("/api/v1/staff/engagement/clients")
    assert resp.status_code == 200, resp.text
    for item in resp.json()["items"]:
        if item["client_id"] == client_id:
            return item
    return None


def _publish_v1_plan(client_web: httpx.Client, fixtures: dict) -> dict:
    answers = fixtures["clients"]["demo_client"]["answers"]
    saved = client_web.put(
        "/api/v1/clients/me/questionnaire",
        json={"expected_revision_id": None, "save_as": "complete", "answers": answers},
    )
    assert saved.status_code == 200, saved.text

    req = client_web.post(
        "/api/v1/plans/requests",
        headers={"Idempotency-Key": f"plan-req-{uuid4().hex}"},
        json={"mode": "new_plan"},
    )
    assert req.status_code == 201, req.text
    req_data = req.json()
    option_id = req_data["options"][0]["option_id"]

    confirmed = client_web.post(
        f"/api/v1/plans/requests/{req_data['request_id']}/confirm",
        headers={"Idempotency-Key": f"plan-confirm-{uuid4().hex}"},
        json={"option_id": option_id},
    )
    assert confirmed.status_code == 201, confirmed.text

    current = client_web.get("/api/v1/plans/current")
    assert current.status_code == 200, current.text
    return current.json()["current"]


def test_slice35_retention_intelligence_and_soft_return_live(fixtures):
    actors = _seed_actors()
    client_id = actors["client"]
    staff_id = actors["staff"]

    with (
        _login_client(client_id) as client_web,
        _login_client(staff_id) as staff_web,
        _login_client(actors["outsider"]) as outsider_web,
    ):
        # 1. Newly assigned client appears in GET /api/v1/staff/engagement/clients with no_visits_yet
        assert client_web.get("/api/v1/staff/engagement/clients").status_code == 403
        assert outsider_web.get("/api/v1/staff/engagement/clients").json() == {"items": [], "total": 0, "has_more": False}

        initial_row = _staff_client_row(staff_web, client_id)
        assert initial_row is not None
        assert initial_row["visit_status"] == "no_visits_yet"
        assert initial_row["last_visited_at"] is None
        assert initial_row["days_absent"] is None
        assert initial_row["current_status"] is None
        assert initial_row["is_returning"] is False
        assert initial_row["risk_score"] is None
        assert initial_row["enabled_channels"] == ["inbox"]

        # 2. Staff confirms 15d-old visit -> outbox relay -> sleeping; set_prior + bayesian_update + duplicate 409
        visit_15d = (datetime.now(timezone.utc) - timedelta(days=15)).replace(microsecond=0)
        _confirm_visit(staff_web, client_id, visit_15d)
        _wait_for_outbox_delivery(client_id, 1)

        sleeping_row = _wait_until(
            lambda: (
                row
                if (row := _staff_client_row(staff_web, client_id)) and row["visit_status"] == "has_visits"
                else None
            ),
            desc=f"Engagement summary propagation for {client_id}",
        )
        assert sleeping_row["days_absent"] == 15
        assert sleeping_row["current_status"] == "sleeping"
        assert sleeping_row["is_returning"] is False

        prior_resp = staff_web.post(
            f"/api/v1/staff/engagement/clients/{client_id}/risk",
            json={"operation": "set_prior", "prior": 0.85, "risk_source": "manual_staff"},
        )
        assert prior_resp.status_code == 200, prior_resp.text
        prior_body = prior_resp.json()
        assert prior_body["operation"] == "set_prior"
        assert prior_body["risk_score"] == pytest.approx(0.85)
        assert prior_body["risk_model_version"] == "manual_prior_v1"
        assert prior_body["current_status"] == "sleeping"
        assert prior_body["is_returning"] is False

        bayes_resp = staff_web.post(
            f"/api/v1/staff/engagement/clients/{client_id}/risk",
            json={"operation": "bayesian_update", "preset": "return_visit_confirmed"},
        )
        assert bayes_resp.status_code == 200, bayes_resp.text
        bayes_body = bayes_resp.json()
        assert bayes_body["operation"] == "bayesian_update"
        assert bayes_body["prior_score"] == pytest.approx(0.85)
        assert bayes_body["risk_score"] == pytest.approx(0.5484, abs=1e-3)
        assert bayes_body["risk_source"] == "return_visit_confirmed"
        assert bayes_body["risk_model_version"] == "bayes_v1_reference"
        assert bayes_body["current_status"] == "sleeping"
        assert bayes_body["is_returning"] is False

        dup_resp = staff_web.post(
            f"/api/v1/staff/engagement/clients/{client_id}/risk",
            json={"operation": "bayesian_update", "preset": "return_visit_confirmed"},
        )
        assert dup_resp.status_code == 409, dup_resp.text
        assert dup_resp.json()["error"]["code"] == "DUPLICATE_RISK_SIGNAL"

        after_risk_row = _staff_client_row(staff_web, client_id)
        assert after_risk_row["risk_score"] == pytest.approx(0.5484, abs=1e-3)
        assert after_risk_row["current_status"] == "sleeping"
        assert after_risk_row["early_signal"] is True

        # 3. DSS recommend-strategy under balanced & retention_priority -> persisted in GET .../decisions
        bal_resp = staff_web.post(
            f"/api/v1/staff/engagement/clients/{client_id}/recommend-strategy",
            json={"weight_profile": "balanced"},
        )
        assert bal_resp.status_code == 200, bal_resp.text
        bal = bal_resp.json()
        assert bal["weight_profile"] == "balanced"
        assert bal["recommended_strategy"] == "Strat_SoftReturnLightPlan"
        assert bal["ranked"][0]["strategy_id"] == "Strat_SoftReturnLightPlan"
        assert bal["ranked"][0]["score"] == pytest.approx(0.8100, abs=1e-6)
        assert bal["close_call"] is False
        assert [item["strategy_id"] for item in bal["excluded"]] == ["MassPromoPush"]

        ret_resp = staff_web.post(
            f"/api/v1/staff/engagement/clients/{client_id}/recommend-strategy",
            json={"weight_profile": "retention_priority"},
        )
        assert ret_resp.status_code == 200, ret_resp.text
        ret = ret_resp.json()
        assert ret["weight_profile"] == "retention_priority"
        assert ret["recommended_strategy"] == "Strat_PersonalCheckIn"
        assert ret["ranked"][0]["strategy_id"] == "Strat_PersonalCheckIn"
        assert ret["ranked"][0]["score"] == pytest.approx(0.7500, abs=1e-6)
        assert ret["close_call"] is True

        decisions_resp = staff_web.get(f"/api/v1/staff/engagement/clients/{client_id}/decisions")
        assert decisions_resp.status_code == 200, decisions_resp.text
        decisions = decisions_resp.json()["items"]
        assert [item["decision_id"] for item in decisions] == [ret["decision_id"], bal["decision_id"]]
        assert decisions[0]["recommended_strategy"] == "Strat_PersonalCheckIn"
        assert decisions[0]["close_call"] is True
        assert decisions[1]["recommended_strategy"] == "Strat_SoftReturnLightPlan"
        assert decisions[1]["close_call"] is False

        # 4. Client publishes v1 plan; staff confirms fresh return visit today -> is_returning=True;
        #    client calls soft_return (omitted break_days -> 15, rpe=7) -> confirms -> v2 active with reduced load
        v1_plan = _publish_v1_plan(client_web, fixtures)
        v1_id = v1_plan["plan_version_id"]
        assert v1_plan["version_no"] == 1
        assert v1_plan["version_status"] == "active"

        visit_today = (datetime.now(timezone.utc) - timedelta(seconds=10)).replace(microsecond=0)
        _confirm_visit(staff_web, client_id, visit_today)
        _wait_for_outbox_delivery(client_id, 2)

        returning_row = _wait_until(
            lambda: (
                row
                if (row := _staff_client_row(staff_web, client_id)) and row["is_returning"] is True
                else None
            ),
            desc=f"ReturningClient transition for {client_id}",
        )
        assert returning_row["current_status"] == "active"
        assert returning_row["previous_status"] == "sleeping"
        assert returning_row["days_absent"] == 0
        assert returning_row["returning_since"] is not None

        sr_req_resp = client_web.post(
            "/api/v1/plans/requests",
            headers={"Idempotency-Key": f"soft-return-req-{uuid4().hex}"},
            json={"mode": "soft_return", "base_plan_version_id": v1_id, "rpe": 7},
        )
        assert sr_req_resp.status_code == 201, sr_req_resp.text
        sr_req = sr_req_resp.json()
        assert sr_req["mode"] == "soft_return"
        assert sr_req["status"] == "options_ready"
        assert sr_req["review"] is None
        assert sr_req["base_plan_version_id"] == v1_id

        expected_k_load = evaluate_mamdani(rpe=7, break_days=15).k_load
        sr_details = sr_req["soft_return"]
        assert sr_details["model_version"] == "mamdani_v1_rule_based"
        assert sr_details["base_version_no"] == 1
        assert sr_details["break_days"] == 15
        assert sr_details["break_days_source"] == "confirmed_visits"
        assert sr_details["rpe"] == 7
        assert sr_details["rpe_source"] == "explicit"
        assert sr_details["k_load"] == pytest.approx(expected_k_load, abs=1e-6)
        assert sr_details["reason_codes"] == ["SOFT_RETURN_APPLIED"]
        assert len(sr_details["changes"]) >= 1

        sr_option_id = sr_req["options"][0]["option_id"]
        sr_confirm = client_web.post(
            f"/api/v1/plans/requests/{sr_req['request_id']}/confirm",
            headers={"Idempotency-Key": f"soft-return-confirm-{uuid4().hex}"},
            json={"option_id": sr_option_id, "base_plan_version_id": v1_id},
        )
        assert sr_confirm.status_code == 201, sr_confirm.text
        sr_pub = sr_confirm.json()
        assert sr_pub["version_status"] == "active"
        assert sr_pub["plan_version_id"] != v1_id

        v2_resp = client_web.get("/api/v1/plans/current")
        assert v2_resp.status_code == 200, v2_resp.text
        v2_plan = v2_resp.json()["current"]
        assert v2_plan["plan_version_id"] == sr_pub["plan_version_id"]
        assert v2_plan["version_no"] == 2
        assert v2_plan["version_status"] == "active"
        assert v2_plan["execution_allowed"] is True

        for s1, s2 in zip(v1_plan["sessions"], v2_plan["sessions"], strict=True):
            for p1, p2 in zip(s1["positions"], s2["positions"], strict=True):
                rx1 = p1["prescription"]
                rx2 = p2["prescription"]
                assert rx1["kind"] == rx2["kind"]
                assert rx1["sets"] == rx2["sets"]
                measure = "duration_seconds" if rx1["kind"] == "timed" else "reps"
                expected_val = max(1, int(rx1[measure] * sr_details["k_load"]))
                assert rx2[measure] == expected_val
                assert rx2[measure] < rx1[measure]
