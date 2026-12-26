from contextlib import contextmanager
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest


pytestmark = pytest.mark.skipif(
    not os.environ.get("MAILPIT_ORIGIN"),
    reason="Live engagement + Mailpit tests require MAILPIT_ORIGIN",
)

QUEUES_WAIT_SECONDS = 15.0


def _project() -> str:
    return os.environ.get("TEST_COMPOSE_PROJECT", "sportclubai-engagement-test")


def _origin() -> str:
    return os.environ.get("TEST_ORIGIN", "http://127.0.0.1:5194").rstrip("/")


def _mailpit_origin() -> str:
    return os.environ["MAILPIT_ORIGIN"].rstrip("/")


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


def _seed_actors(*, assign_to_staff: bool = True) -> dict[str, str]:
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

client_id, staff_id, outsider_id, assign_flag = sys.argv[1:]
password = os.environ["DEMO_PASSWORD"]
with Session.begin() as db:
    for actor_id, role in [(client_id, "client"), (staff_id, "staff"), (outsider_id, "staff")]:
        salt = secrets.token_hex(16)
        digest = password_hash(password, salt)
        db.add(Client(id=UUID(actor_id), username=actor_id, role=role, password_hash=f"{salt}:{digest}"))
    if assign_flag == "1":
        db.flush()
        db.add(StaffClientAccess(staff_id=UUID(staff_id), client_id=UUID(client_id)))
"""
    _compose(
        "exec", "-T", "-e", f"DEMO_PASSWORD={_demo_password()}",
        "clients", "python", "-c", script,
        client_id, staff_id, outsider_id, "1" if assign_to_staff else "0",
    )
    return {"client": client_id, "staff": staff_id, "outsider": outsider_id}


def _assign_staff(staff_id: str, client_id: str) -> None:
    script = """
import sys
from uuid import UUID
from backend.clients.auth import StaffClientAccess
from backend.clients.db import Session

staff_id, client_id = map(UUID, sys.argv[1:])
with Session.begin() as db:
    if db.get(StaffClientAccess, (staff_id, client_id)) is None:
        db.add(StaffClientAccess(staff_id=staff_id, client_id=client_id))
"""
    _compose("exec", "-T", "clients", "python", "-c", script, staff_id, client_id)


@contextmanager
def _login_client(username: str):
    with httpx.Client(base_url=_origin(), timeout=10.0) as web:
        resp = web.post("/api/v1/auth/login", json={"username": username, "password": _demo_password()})
        assert resp.status_code == 200, resp.text
        yield web


def _confirm_visit(staff_web: httpx.Client, client_id: str, visited_at: datetime, *, key: str | None = None) -> dict:
    resp = staff_web.post(
        f"/api/v1/staff/training/clients/{client_id}/visits",
        headers={"Idempotency-Key": key or f"visit-{uuid4().hex}"},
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
        text("SELECT id, visit_id, event_type, delivered_at, attempt_count, last_error FROM outbox_events WHERE payload->>'client_id' = :cid ORDER BY created_at ASC"),
        {"cid": sys.argv[1]},
    ).mappings().all()
    print(json.dumps([dict(r) for r in rows], default=str))
"""
    return json.loads(_compose("exec", "-T", "training", "python", "-c", script, client_id))


def _engagement_summary(client_id: str) -> dict | None:
    script = """
import json
import sys
from uuid import UUID
from backend.engagement.db import Session
from backend.engagement.models import ActivitySummary

with Session() as db:
    row = db.get(ActivitySummary, UUID(sys.argv[1]))
    if row is None:
        print("null")
    else:
        print(json.dumps({
            "client_id": str(row.client_id),
            "last_visit_id": str(row.last_visit_id),
            "last_visited_at": row.last_visited_at.isoformat(),
            "absence_period_key": row.absence_period_key,
            "risk_score": row.risk_score,
            "next_check_at": row.next_check_at.isoformat(),
        }))
"""
    return json.loads(_compose("exec", "-T", "engagement", "python", "-c", script, client_id))


def _wait_for_outbox_delivery(client_id: str, expected_count: int) -> list[dict]:
    def _done():
        rows = _training_outbox_rows(client_id)
        if len(rows) >= expected_count and all(row["delivered_at"] is not None for row in rows[:expected_count]):
            return rows
        return None

    return _wait_until(_done, desc=f"delivery of {expected_count} outbox event(s) for {client_id}")


def _dispatch_due_campaigns() -> list[str]:
    out = _compose(
        "exec", "-T", "celery-worker",
        "python", "-c",
        "import json; from backend.engagement.tasks import dispatch_due_campaigns; print(json.dumps(dispatch_due_campaigns()))",
    )
    return json.loads(out)


def _mailpit_messages_for(recipient: str) -> list[dict]:
    resp = httpx.get(f"{_mailpit_origin()}/api/v1/messages", timeout=5.0)
    assert resp.status_code == 200, resp.text
    messages = resp.json().get("messages", [])
    matched = []
    target = recipient.lower()
    for msg in messages:
        recipients = [entry.get("Address", "").lower() for entry in msg.get("To", [])]
        if target in recipients:
            matched.append(msg)
    return matched


def _publish_active_plan(client_web: httpx.Client, fixtures: dict) -> dict:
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
    return confirmed.json()


def test_a09_visit_outbox_relay_and_monotonic_last_visited_at():
    actors = _seed_actors()
    client_id = actors["client"]
    staff_id = actors["staff"]

    with (
        _login_client(client_id) as client_web,
        _login_client(staff_id) as staff_web,
        _login_client(actors["outsider"]) as outsider_web,
        httpx.Client(base_url=_origin(), timeout=10.0) as anon_web,
    ):
        assert anon_web.get("/api/v1/messages").status_code == 401
        assert anon_web.get("/internal/v1/events/visit-confirmed").status_code == 404
        assert anon_web.post("/internal/v1/events/visit-confirmed", json={}).status_code == 404
        assert client_web.get("/api/v1/staff/engagement/campaigns").status_code == 403
        assert staff_web.get("/api/v1/messages").status_code == 403

        visit_15d = (datetime.now(timezone.utc) - timedelta(days=15)).replace(microsecond=0)
        first_visit = _confirm_visit(staff_web, client_id, visit_15d)

        _wait_for_outbox_delivery(client_id, 1)
        summary = _wait_until(
            lambda: _engagement_summary(client_id),
            desc=f"Engagement ActivitySummary creation for {client_id}",
        )
        assert summary["last_visit_id"] == first_visit["visit_id"]
        assert datetime.fromisoformat(summary["last_visited_at"]) == visit_15d

        camp_resp = staff_web.post(
            "/api/v1/staff/engagement/campaigns",
            json={
                "name": f"A09 Audience Probe {uuid4().hex[:8]}",
                "status": "paused",
                "absence_days_threshold": 14,
                "channels": ["inbox"],
                "subject_template": "Проверка порога 14 дней",
                "body_template": "Тестовое сообщение",
                "action_path": None,
            },
        )
        assert camp_resp.status_code == 201, camp_resp.text
        camp_id = camp_resp.json()["id"]

        audience = staff_web.get(f"/api/v1/staff/engagement/campaigns/{camp_id}/audience")
        assert audience.status_code == 200, audience.text
        assert audience.json()["items"] == [
            {
                "client_id": client_id,
                "days_absent": 15,
                "eligible": True,
                "early_signal": False,
                "reason_codes": ["ABSENCE_THRESHOLD_REACHED"],
            }
        ]
        assert outsider_web.get(f"/api/v1/staff/engagement/campaigns/{camp_id}/audience").status_code == 404

        # Replay exact event_id inside engagement to confirm idempotent duplicate handling.
        outbox_rows = _training_outbox_rows(client_id)
        event_id = outbox_rows[0]["id"]
        replay_status = _compose(
            "exec", "-T", "engagement",
            "python", "-c",
            """
import json, sys
from uuid import UUID
from datetime import datetime
from backend.engagement.db import Session
from backend.engagement.ingestion import VisitConfirmedEvent, ingest_visit_confirmed

event = VisitConfirmedEvent(
    event_id=UUID(sys.argv[1]),
    client_id=UUID(sys.argv[2]),
    visit_id=UUID(sys.argv[3]),
    occurred_at=datetime.fromisoformat(sys.argv[4]),
)
with Session() as db:
    res = ingest_visit_confirmed(db, event)
    print(json.dumps(res.model_dump()))
""",
            event_id, client_id, first_visit["visit_id"], visit_15d.isoformat(),
        )
        assert json.loads(replay_status)["status"] == "duplicate"

        # Confirm an older visit (20 days ago) via Training API and wait for outbox delivery.
        visit_20d = visit_15d - timedelta(days=5)
        _confirm_visit(staff_web, client_id, visit_20d)
        _wait_for_outbox_delivery(client_id, 2)

        after_older = _engagement_summary(client_id)
        assert after_older["last_visit_id"] == first_visit["visit_id"]
        assert datetime.fromisoformat(after_older["last_visited_at"]) == visit_15d
        assert after_older["absence_period_key"] == summary["absence_period_key"]

        visits_list = staff_web.get(f"/api/v1/staff/training/clients/{client_id}/visits")
        assert visits_list.status_code == 200
        assert datetime.fromisoformat(visits_list.json()["last_visited_at"]) == visit_15d


def test_a10_14_day_campaign_delivers_inbox_and_mailpit_without_duplicates():
    actors = _seed_actors()
    client_id = actors["client"]
    staff_id = actors["staff"]

    other_actors = _seed_actors(assign_to_staff=False)
    other_client_id = other_actors["client"]
    _assign_staff(staff_id, other_client_id)

    uid = uuid4().hex[:8]
    email_addr = f"demo-{uid}@example.test"
    subject = f"Возвращайтесь в зал {uid}"
    body_text = f"Мы подготовили ваш план, ждём на тренировке ({uid})."
    camp_id: str | None = None

    with (
        _login_client(client_id) as client_web,
        _login_client(other_client_id) as other_web,
        _login_client(staff_id) as staff_web,
    ):
        try:
            visit_15d = (datetime.now(timezone.utc) - timedelta(days=15)).replace(microsecond=0)
            visit_8d = (datetime.now(timezone.utc) - timedelta(days=8)).replace(microsecond=0)
            _confirm_visit(staff_web, client_id, visit_15d)
            _confirm_visit(staff_web, other_client_id, visit_8d)
            _wait_for_outbox_delivery(client_id, 1)
            _wait_for_outbox_delivery(other_client_id, 1)
            _wait_until(lambda: _engagement_summary(client_id), desc="summary for client_id")
            _wait_until(lambda: _engagement_summary(other_client_id), desc="summary for other_client_id")

            # Mark 8-day client as early OWL risk >= 0.50 to verify 14-day campaign still does not trigger.
            _compose(
                "exec", "-T", "engagement",
                "python", "-c",
                """
import sys
from uuid import UUID
from backend.engagement.db import Session
from backend.engagement.models import ActivitySummary

with Session() as db:
    row = db.get(ActivitySummary, UUID(sys.argv[1]))
    row.risk_score = 0.75
    db.commit()
""",
                other_client_id,
            )

            pref_resp = client_web.put(
                "/api/v1/messages/preferences",
                json={"inbox_enabled": True, "email_enabled": True, "email_address": email_addr},
            )
            assert pref_resp.status_code == 200, pref_resp.text
            assert pref_resp.json() == {
                "inbox_enabled": True,
                "email_enabled": True,
                "email_address": email_addr,
            }

            camp_resp = staff_web.post(
                "/api/v1/staff/engagement/campaigns",
                json={
                    "name": f"A10 Кампания 14 дней {uid}",
                    "status": "active",
                    "absence_days_threshold": 14,
                    "channels": ["inbox", "email"],
                    "subject_template": subject,
                    "body_template": body_text,
                    "action_path": "/app/plans/current",
                },
            )
            assert camp_resp.status_code == 201, camp_resp.text
            camp_id = camp_resp.json()["id"]

            audience = staff_web.get(f"/api/v1/staff/engagement/campaigns/{camp_id}/audience").json()["items"]
            by_cid = {row["client_id"]: row for row in audience}
            assert by_cid[client_id]["eligible"] is True
            assert by_cid[other_client_id]["eligible"] is False
            assert by_cid[other_client_id]["early_signal"] is True
            assert "EARLY_OWL_SIGNAL" in by_cid[other_client_id]["reason_codes"]

            _dispatch_due_campaigns()

            inbox_payload = _wait_until(
                lambda: (
                    data if len((data := client_web.get("/api/v1/messages").json())["items"]) == 1 else None
                ),
                desc="1 inbox message for A10 client",
            )
            inbox_msg = inbox_payload["items"][0]
            assert inbox_payload["unread_count"] == 1
            assert inbox_payload["has_history"] is True
            assert inbox_msg["subject"] == subject
            assert inbox_msg["body"] == body_text
            assert inbox_msg["action_path"] == "/app/plans/current"
            assert inbox_msg["reason_code"] == "ABSENCE_THRESHOLD_REACHED"

            mailpit_msgs = _wait_until(
                lambda: (
                    msgs if len((msgs := _mailpit_messages_for(email_addr))) == 1 else None
                ),
                desc=f"1 Mailpit email to {email_addr}",
            )
            assert mailpit_msgs[0]["Subject"] == subject
            detail_resp = httpx.get(
                f"{_mailpit_origin()}/api/v1/message/{mailpit_msgs[0]['ID']}",
                timeout=5.0,
            )
            assert detail_resp.status_code == 200, detail_resp.text
            assert body_text in detail_resp.json().get("Text", "")

            # Re-run dispatch_due_campaigns (including with next_check_at reset) -> 0 duplicates.
            assert _dispatch_due_campaigns() == []
            _compose(
                "exec", "-T", "engagement",
                "python", "-c",
                """
import sys
from datetime import datetime, timezone
from uuid import UUID
from backend.engagement.db import Session
from backend.engagement.models import ActivitySummary

with Session() as db:
    row = db.get(ActivitySummary, UUID(sys.argv[1]))
    row.next_check_at = datetime.now(timezone.utc)
    db.commit()
""",
                client_id,
            )
            assert _dispatch_due_campaigns() == []
            time.sleep(0.5)

            assert len(client_web.get("/api/v1/messages").json()["items"]) == 1
            assert len(_mailpit_messages_for(email_addr)) == 1
            assert other_web.get("/api/v1/messages").json() == {
                "items": [],
                "unread_count": 0,
                "has_history": False,
            }

            deliveries = staff_web.get(
                "/api/v1/staff/engagement/deliveries",
                params={"campaign_id": camp_id, "client_id": client_id},
            )
            assert deliveries.status_code == 200, deliveries.text
            deliv_items = deliveries.json()["items"]
            assert len(deliv_items) == 2
            by_ch = {row["channel"]: row for row in deliv_items}
            assert by_ch["inbox"]["status"] == "sent"
            assert by_ch["email"]["status"] == "sent"
            assert len(by_ch["email"]["attempts"]) == 1
            assert by_ch["email"]["attempts"][0]["status"] == "succeeded"
        finally:
            if camp_id is not None:
                staff_web.patch(f"/api/v1/staff/engagement/campaigns/{camp_id}", json={"status": "paused"})


def test_a11_return_visit_cancels_queued_reminder_keeps_sent_history_and_creates_plan_prompt(fixtures):
    actors = _seed_actors()
    client_id = actors["client"]
    staff_id = actors["staff"]
    uid = uuid4().hex[:8]
    camp1_id: str | None = None
    camp2_id: str | None = None

    with _login_client(client_id) as client_web, _login_client(staff_id) as staff_web:
        try:
            _publish_active_plan(client_web, fixtures)

            # Period 1: visit 16 days ago -> deliver Campaign 1 message ("sent" history).
            visit_16d = (datetime.now(timezone.utc) - timedelta(days=16)).replace(microsecond=0)
            _confirm_visit(staff_web, client_id, visit_16d)
            _wait_for_outbox_delivery(client_id, 1)
            _wait_until(lambda: _engagement_summary(client_id), desc="Period 1 summary")

            camp1_subject = f"Период 1 напоминание {uid}"
            camp1 = staff_web.post(
                "/api/v1/staff/engagement/campaigns",
                json={
                    "name": f"A11 Кампания 1 {uid}",
                    "status": "active",
                    "absence_days_threshold": 14,
                    "channels": ["inbox"],
                    "subject_template": camp1_subject,
                    "body_template": "Первое напоминание",
                    "action_path": None,
                },
            )
            assert camp1.status_code == 201, camp1.text
            camp1_id = camp1.json()["id"]

            _dispatch_due_campaigns()
            _wait_until(
                lambda: (
                    data if len((data := client_web.get("/api/v1/messages").json())["items"]) == 1 else None
                ),
                desc="Period 1 sent inbox message",
            )
            staff_web.patch(f"/api/v1/staff/engagement/campaigns/{camp1_id}", json={"status": "paused"})

            # Period 2: visit 14 days ago (< 7 days gap from 16d, so no return prompt yet; new absence period).
            visit_14d = visit_16d + timedelta(days=2)
            v2 = _confirm_visit(staff_web, client_id, visit_14d)
            _wait_for_outbox_delivery(client_id, 2)
            _wait_until(
                lambda: (
                    s if (s := _engagement_summary(client_id)) and s["last_visit_id"] == v2["visit_id"] else None
                ),
                desc="Period 2 summary update",
            )

            # Create Campaign 2 paused, then atomically activate + queue (without worker delivery) so it stays queued.
            camp2_subject = f"Период 2 напоминание {uid}"
            camp2 = staff_web.post(
                "/api/v1/staff/engagement/campaigns",
                json={
                    "name": f"A11 Кампания 2 {uid}",
                    "status": "paused",
                    "absence_days_threshold": 14,
                    "channels": ["inbox"],
                    "subject_template": camp2_subject,
                    "body_template": "Второе напоминание (должно отмениться)",
                    "action_path": None,
                },
            )
            assert camp2.status_code == 201, camp2.text
            camp2_id = camp2.json()["id"]

            queued_ids = json.loads(
                _compose(
                    "exec", "-T", "engagement",
                    "python", "-c",
                    """
import json, sys
from uuid import UUID
from backend.engagement.campaigns import queue_due_campaign_messages
from backend.engagement.clock import utc_now
from backend.engagement.db import Session
from backend.engagement.models import ActivitySummary, Campaign

camp_id = UUID(sys.argv[1])
client_id = UUID(sys.argv[2])
now_utc = utc_now()
with Session() as db:
    camp = db.get(Campaign, camp_id)
    camp.status = "active"
    summary = db.get(ActivitySummary, client_id)
    summary.next_check_at = now_utc
    db.flush()
    created = queue_due_campaign_messages(db, now=now_utc)
    print(json.dumps([str(mid) for mid in created]))
""",
                    camp2_id, client_id,
                )
            )
            assert len(queued_ids) == 1

            queued_deliv = staff_web.get(
                "/api/v1/staff/engagement/deliveries",
                params={"campaign_id": camp2_id, "client_id": client_id, "status": "queued"},
            )
            assert queued_deliv.status_code == 200, queued_deliv.text
            assert len(queued_deliv.json()["items"]) == 1

            # Confirm a fresh visit today (14 days after Period 2 visit -> >= 7 days break).
            visit_today = (datetime.now(timezone.utc) - timedelta(seconds=10)).replace(microsecond=0)
            _confirm_visit(staff_web, client_id, visit_today)
            _wait_for_outbox_delivery(client_id, 3)

            cancelled_deliv = _wait_until(
                lambda: (
                    rows
                    if len(
                        rows := staff_web.get(
                            "/api/v1/staff/engagement/deliveries",
                            params={"campaign_id": camp2_id, "client_id": client_id, "status": "cancelled"},
                        ).json()["items"]
                    ) == 1
                    else None
                ),
                desc="Period 2 queued reminder cancelled on return visit",
            )
            assert cancelled_deliv[0]["cancel_reason"] == "RETURN_VISIT_CONFIRMED"

            all_deliv = staff_web.get(
                "/api/v1/staff/engagement/deliveries",
                params={"client_id": client_id},
            ).json()["items"]
            assert any(item["campaign_id"] == camp1_id and item["status"] == "sent" for item in all_deliv)
            assert any(item["system_kind"] == "return_plan_review" and item["status"] == "sent" for item in all_deliv)

            inbox = client_web.get("/api/v1/messages").json()["items"]
            subjects = [item["subject"] for item in inbox]
            assert camp1_subject in subjects
            assert camp2_subject not in subjects
            return_msgs = [item for item in inbox if item["reason_code"] == "RETURN_AFTER_BREAK"]
            assert len(return_msgs) == 1
            assert return_msgs[0]["action_path"] == "/app/plans/current"
        finally:
            for cid in (camp1_id, camp2_id):
                if cid is not None:
                    staff_web.patch(f"/api/v1/staff/engagement/campaigns/{cid}", json={"status": "paused"})


def test_live_campaign_scope_revocation_and_club_membership():
    first, second = _seed_actors(), _seed_actors()
    admin_name = f'admin-{uuid4().hex}'
    _compose('exec', '-T', '-e', f'ADMIN_USERNAME={admin_name}', '-e', 'ADMIN_PASSWORD',
             'clients', 'python', '-m', 'backend.clients.admin_api', env={'ADMIN_PASSWORD': _demo_password()})
    path = '/api/v1/staff/engagement/campaigns'
    email = f'scope-{uuid4().hex}@example.test'
    subject = f'Scope verification {uuid4().hex}'
    data = {'name': subject, 'status': 'paused', 'channels': ['email'],
            'subject_template': subject, 'body_template': 'Scope verification'}
    with (_login_client(first['staff']) as staff, _login_client(second['staff']) as outsider,
          _login_client(first['client']) as client, _login_client(admin_name) as admin):
        visit = (datetime.now(timezone.utc) - timedelta(days=20)).replace(microsecond=0)
        for actor, trainer in ((first, staff), (second, outsider)):
            _confirm_visit(trainer, actor['client'], visit)
            _wait_for_outbox_delivery(actor['client'], 1)
            _wait_until(lambda: _engagement_summary(actor['client']), desc='scope summary')
        assert client.put('/api/v1/messages/preferences', json={
            'inbox_enabled': True, 'email_enabled': True, 'email_address': email}).status_code == 200
        response = staff.post(path, json=data)
        assert response.status_code == 201
        campaign = response.json()['id']
        try:
            assert {item['client_id'] for item in staff.get(f'{path}/{campaign}/audience').json()['items']} == {first['client']}
            assert outsider.patch(f'{path}/{campaign}', json={'status': 'active'}).status_code == 404
            club = admin.post(path, json=data | {'scope': 'club'}).json()['id']
            club_path = f'{path}/{club}/audience'
            club_clients = {item['client_id'] for item in admin.get(club_path).json()['items']}
            assert {first['client'], second['client']} <= club_clients
            assert admin.patch(f"/api/v1/admin/accounts/{second['client']}", json={'disabled': True}).status_code == 200
            assert second['client'] not in {item['client_id'] for item in admin.get(club_path).json()['items']}
            queued = json.loads(_compose('exec', '-T', 'engagement', 'python', '-c', '''
import json, sys
from uuid import UUID
from sqlalchemy import select
from backend.engagement.campaigns import queue_due_campaign_messages, deliver_message_now
from backend.engagement.clock import utc_now
from backend.engagement.db import Session
from backend.engagement.models import ActivitySummary, Campaign, Message
from unittest.mock import patch
cid, actor = map(UUID, sys.argv[1:])
with Session() as db:
    db.get(Campaign, cid).status = 'active'
    db.get(ActivitySummary, actor).next_check_at = utc_now()
    db.flush()
    queue_due_campaign_messages(db)
    rows = db.scalars(select(Message).where(Message.campaign_id == cid)).all()
    assert len(rows) == 1 and rows[0].client_id == actor
    mid = rows[0].id
    with patch.dict('os.environ', {'CLIENTS_URL': 'http://127.0.0.1:1'}):
        assert deliver_message_now(db, mid) == 'queued'
    print(json.dumps(str(mid)))
''', campaign, first['client']))
            assert _mailpit_messages_for(email) == []
            assignment = f"/api/v1/admin/staff/{first['staff']}/clients/{first['client']}"
            assert admin.delete(assignment).status_code == 200
            result = _compose('exec', '-T', 'engagement', 'python', '-c', '''
import sys
from uuid import UUID
from backend.engagement.campaigns import deliver_message_now
from backend.engagement.db import Session
from backend.engagement.models import Message
with Session() as db:
    mid = UUID(sys.argv[1])
    assert deliver_message_now(db, mid) == 'cancelled'
    assert db.get(Message, mid).cancel_reason == 'SCOPE_REVOKED'
print('cancelled')
''', queued)
            assert result == 'cancelled'
            assert _mailpit_messages_for(email) == []
        finally:
            admin.patch(f'{path}/{campaign}', json={'status': 'paused'})
