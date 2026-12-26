from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

from backend.common import COOKIE
from backend.engagement import db as engagement_db
from backend.engagement.campaigns import queue_due_campaign_messages
from backend.engagement.clock import ensure_utc, make_period_key
from backend.engagement.main import app as engagement_app
from backend.engagement.models import (
    ActivitySummary,
    Campaign,
    DeliveryAttempt,
    DeliveryPreference,
    Message,
)


@pytest.fixture
def engagement_session(monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Asia/Novosibirsk")
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    engagement_db.Base.metadata.create_all(engine)
    factory = engagement_db.sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        engine.dispose()


@pytest.fixture
def staff_api_client(engagement_session, monkeypatch):
    monkeypatch.setenv("CLIENTS_URL", "http://clients.internal")
    monkeypatch.setenv("SERVICE_KEY", "test-service-key")

    sessions: dict[str, tuple[UUID, str]] = {}
    staff_assignments: dict[UUID, list[UUID]] = {}

    def _mock_clients_get(url, headers=None, cookies=None, timeout=None):
        assert headers == {"X-Service-Key": "test-service-key"}
        token = (cookies or {}).get(COOKIE)
        if not token or token not in sessions:
            return httpx.Response(401, json={"error": "unauthenticated"}, request=httpx.Request("GET", url))
        actor_id, role = sessions[token]
        if url == "http://clients.internal/internal/v1/auth/session":
            return httpx.Response(
                200,
                json={"client_id": str(actor_id), "role": role},
                request=httpx.Request("GET", url),
            )
        if url == "http://clients.internal/internal/v1/auth/staff/clients":
            if role != "staff":
                return httpx.Response(403, json={"error": "forbidden"}, request=httpx.Request("GET", url))
            return httpx.Response(
                200,
                json={"client_ids": [str(cid) for cid in staff_assignments.get(actor_id, [])]},
                request=httpx.Request("GET", url),
            )
        raise AssertionError(f"Unexpected Clients URL: {url}")

    def _mock_clients_post(url, *, json, headers, timeout):
        assert url == "http://clients.internal/internal/v1/auth/campaign-scopes"
        assert headers == {"X-Service-Key": "test-service-key"}
        roles = dict(sessions.values())
        items = []
        for actor in json["actors"]:
            actor_id = UUID(actor["actor_id"])
            authorized = roles.get(actor_id) == ("admin" if actor["scope"] == "club" else "staff")
            ids = staff_assignments.get(actor_id, []) if authorized else []
            items.append(actor | {"authorized": authorized, "client_ids": [str(cid) for cid in ids]})
        return httpx.Response(200, json={"items": items}, request=httpx.Request("POST", url))

    monkeypatch.setattr("backend.auth_client.httpx.get", _mock_clients_get)
    monkeypatch.setattr("backend.auth_client.httpx.post", _mock_clients_post)

    def _override_db():
        with engagement_session() as session:
            yield session

    engagement_app.dependency_overrides[engagement_db.database] = _override_db
    client = TestClient(engagement_app)

    def _as_actor(actor_id: UUID, role: str = "staff", assigned_clients: list[UUID] | None = None) -> dict[str, str]:
        token = f"tok-{uuid4()}"
        sessions[token] = (actor_id, role)
        if role in ("staff", "admin"):
            staff_assignments[actor_id] = list(assigned_clients or [])
        return {"Cookie": f"{COOKIE}={token}"}

    try:
        yield client, engagement_session, _as_actor
    finally:
        engagement_app.dependency_overrides.clear()


def test_client_role_cannot_access_staff_engagement_routes(staff_api_client):
    client, session_factory, as_actor = staff_api_client
    client_headers = as_actor(uuid4(), role="client")
    missing_id = uuid4()

    requests = [
        ("GET", "/api/v1/staff/engagement/campaigns", None),
        (
            "POST",
            "/api/v1/staff/engagement/campaigns",
            {
                "name": "Test",
                "status": "active",
                "absence_days_threshold": 14,
                "channels": ["inbox"],
                "subject_template": "Subj",
                "body_template": "Body",
            },
        ),
        ("PATCH", f"/api/v1/staff/engagement/campaigns/{missing_id}", {"status": "paused"}),
        ("GET", f"/api/v1/staff/engagement/campaigns/{missing_id}/audience", None),
        ("GET", "/api/v1/staff/engagement/deliveries", None),
    ]
    for method, path, body in requests:
        unauth = client.request(method, path, json=body)
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "UNAUTHENTICATED"

        forbidden = client.request(method, path, headers=client_headers, json=body)
        assert forbidden.status_code == 403
        assert forbidden.json()["error"]["code"] == "FORBIDDEN"

    with session_factory() as db:
        assert db.scalars(select(Campaign)).all() == []


def test_engagement_main_mounts_all_routers(staff_api_client, monkeypatch):
    client, _session_factory, as_actor = staff_api_client
    monkeypatch.setattr("backend.engagement.main.check_db_ready", lambda: True)

    ready_res = client.get("/health/ready")
    assert ready_res.status_code == 200
    assert ready_res.json() == {"status": "ready"}

    client_headers = as_actor(uuid4(), role="client")
    msg_res = client.get("/api/v1/messages", headers=client_headers)
    assert msg_res.status_code == 200
    assert msg_res.json() == {"items": [], "unread_count": 0, "has_history": False}

    staff_headers = as_actor(uuid4(), role="staff")
    camp_res = client.get("/api/v1/staff/engagement/campaigns", headers=staff_headers)
    assert camp_res.status_code == 200
    assert camp_res.json() == {"items": []}

    deliv_res = client.get("/api/v1/staff/engagement/deliveries", headers=staff_headers)
    assert deliv_res.status_code == 200
    assert deliv_res.json() == {"items": [], "has_more": False}

    ingest_res = client.post(
        "/internal/v1/events/visit-confirmed",
        headers={"X-Service-Key": "test-service-key"},
        json={
            "event_id": str(uuid4()),
            "client_id": str(uuid4()),
            "visit_id": str(uuid4()),
            "occurred_at": "2026-12-01T10:00:00Z",
        },
    )
    assert ingest_res.status_code == 200
    assert ingest_res.json()["status"] == "processed"


def test_staff_campaign_crud_and_validation(staff_api_client):
    client, session_factory, as_actor = staff_api_client
    now_utc = datetime.now(timezone.utc)
    visit_15d_ago = now_utc - timedelta(days=15)
    future_check = now_utc + timedelta(days=2)
    past_check = now_utc - timedelta(hours=3)
    due_client_id = uuid4()
    past_client_id = uuid4()
    staff_headers = as_actor(uuid4(), role="staff", assigned_clients=[due_client_id, past_client_id])

    with session_factory() as db:
        db.add(
            ActivitySummary(
                client_id=due_client_id,
                last_visit_id=uuid4(),
                last_visited_at=visit_15d_ago,
                absence_period_key=make_period_key(visit_15d_ago, uuid4()),
                risk_score=0.65,
                next_check_at=future_check,
            )
        )
        db.add(
            ActivitySummary(
                client_id=past_client_id,
                last_visit_id=uuid4(),
                last_visited_at=visit_15d_ago,
                absence_period_key=make_period_key(visit_15d_ago, uuid4()),
                risk_score=0.40,
                next_check_at=past_check,
            )
        )
        db.commit()

    # Empty initial list
    empty_res = client.get("/api/v1/staff/engagement/campaigns", headers=staff_headers)
    assert empty_res.status_code == 200
    assert empty_res.json() == {"items": []}

    # Reject invalid payloads with 422
    invalid_creates = [
        {
            "name": "Bad threshold",
            "status": "active",
            "absence_days_threshold": 0,
            "channels": ["inbox"],
            "subject_template": "Subj",
            "body_template": "Body",
        },
        {
            "name": "Empty channels",
            "status": "active",
            "absence_days_threshold": 14,
            "channels": [],
            "subject_template": "Subj",
            "body_template": "Body",
        },
        {
            "name": "Unsupported channel",
            "status": "active",
            "absence_days_threshold": 14,
            "channels": ["sms"],
            "subject_template": "Subj",
            "body_template": "Body",
        },
        {
            "name": "Blank subject",
            "status": "active",
            "absence_days_threshold": 14,
            "channels": ["inbox"],
            "subject_template": "   ",
            "body_template": "Body",
        },
        {
            "name": "Blank body",
            "status": "active",
            "absence_days_threshold": 14,
            "channels": ["inbox"],
            "subject_template": "Subj",
            "body_template": "   ",
        },
        {
            "name": "   ",
            "status": "active",
            "absence_days_threshold": 14,
            "channels": ["inbox"],
            "subject_template": "Subj",
            "body_template": "Body",
        },
        {
            "name": "Bool threshold",
            "status": "active",
            "absence_days_threshold": True,
            "channels": ["inbox"],
            "subject_template": "Subj",
            "body_template": "Body",
        },
        {
            "name": "Extra field",
            "status": "active",
            "absence_days_threshold": 14,
            "channels": ["inbox"],
            "subject_template": "Subj",
            "body_template": "Body",
            "unexpected": 1,
        },
    ]
    for bad_payload in invalid_creates:
        bad_res = client.post("/api/v1/staff/engagement/campaigns", headers=staff_headers, json=bad_payload)
        assert bad_res.status_code == 422, f"Expected 422 for {bad_payload!r}"
        assert bad_res.json()["error"]["code"] == "INVALID_INPUT"

    # Creating a paused campaign keeps future next_check_at untouched
    paused_res = client.post(
        "/api/v1/staff/engagement/campaigns",
        headers=staff_headers,
        json={
            "name": "  Пауза 14 дней  ",
            "status": "paused",
            "absence_days_threshold": 14,
            "channels": ["inbox", "inbox"],
            "subject_template": "  Давно не виделись  ",
            "body_template": "  Ждём вас на тренировке  ",
            "action_path": "  /app/plans/current  ",
        },
    )
    assert paused_res.status_code == 201
    paused_camp = paused_res.json()
    assert paused_camp["name"] == "Пауза 14 дней"
    assert paused_camp["status"] == "paused"
    assert paused_camp["absence_days_threshold"] == 14
    assert paused_camp["channels"] == ["inbox"]
    assert paused_camp["subject_template"] == "Давно не виделись"
    assert paused_camp["body_template"] == "Ждём вас на тренировке"
    assert paused_camp["action_path"] == "/app/plans/current"

    with session_factory() as db:
        assert ensure_utc(db.get(ActivitySummary, due_client_id).next_check_at) == future_check
        assert ensure_utc(db.get(ActivitySummary, past_client_id).next_check_at) == past_check

    # Resuming the paused campaign pulls future next_check_at back via LEAST(next_check_at, now)
    resumed_res = client.patch(
        f"/api/v1/staff/engagement/campaigns/{paused_camp['id']}",
        headers=staff_headers,
        json={"status": "active"},
    )
    assert resumed_res.status_code == 200
    assert resumed_res.json()["status"] == "active"

    with session_factory() as db:
        due_row = db.get(ActivitySummary, due_client_id)
        past_row = db.get(ActivitySummary, past_client_id)
        assert ensure_utc(due_row.next_check_at) <= datetime.now(timezone.utc)
        assert ensure_utc(past_row.next_check_at) == past_check

        # Beat/dispatcher picks up due_client_id immediately on the next tick
        created_msg_ids = queue_due_campaign_messages(db)
        assert len(created_msg_ids) == 2
        queued_clients = {db.get(Message, mid).client_id for mid in created_msg_ids}
        assert due_client_id in queued_clients

    # Clearing action_path via PATCH null succeeds
    clear_path_res = client.patch(
        f"/api/v1/staff/engagement/campaigns/{paused_camp['id']}",
        headers=staff_headers,
        json={"action_path": None},
    )
    assert clear_path_res.status_code == 200
    assert clear_path_res.json()["action_path"] is None

    # Push next_check_at into the future again and test creating an active campaign
    with session_factory() as db:
        db.get(ActivitySummary, due_client_id).next_check_at = future_check
        db.commit()

    active_res = client.post(
        "/api/v1/staff/engagement/campaigns",
        headers=staff_headers,
        json={
            "name": "14 дней без визита",
            "status": "active",
            "absence_days_threshold": 14,
            "channels": ["inbox", "email"],
            "subject_template": "Пора вернуться в клуб",
            "body_template": "Запишитесь на удобную тренировку.",
            "action_path": "",
        },
    )
    assert active_res.status_code == 201
    active_camp = active_res.json()
    assert active_camp["action_path"] is None
    assert active_camp["channels"] == ["inbox", "email"]

    with session_factory() as db:
        assert ensure_utc(db.get(ActivitySummary, due_client_id).next_check_at) <= datetime.now(timezone.utc)
        db.get(ActivitySummary, due_client_id).next_check_at = future_check
        db.commit()

    # Lowering threshold on an active campaign pulls future next_check_at back
    lower_res = client.patch(
        f"/api/v1/staff/engagement/campaigns/{active_camp['id']}",
        headers=staff_headers,
        json={"absence_days_threshold": 10},
    )
    assert lower_res.status_code == 200
    assert lower_res.json()["absence_days_threshold"] == 10

    with session_factory() as db:
        assert ensure_utc(db.get(ActivitySummary, due_client_id).next_check_at) <= datetime.now(timezone.utc)

    # Pause via PATCH and reject invalid PATCH values + missing campaign
    pause_res = client.patch(
        f"/api/v1/staff/engagement/campaigns/{active_camp['id']}",
        headers=staff_headers,
        json={"status": "paused", "channels": ["email"]},
    )
    assert pause_res.status_code == 200
    assert pause_res.json()["status"] == "paused"
    assert pause_res.json()["channels"] == ["email"]

    for bad_patch in (
        {"absence_days_threshold": 0},
        {"channels": []},
        {"channels": ["push"]},
        {"subject_template": "   "},
        {"status": "deleted"},
        {"name": None},
        {"channels": None},
    ):
        err = client.patch(
            f"/api/v1/staff/engagement/campaigns/{active_camp['id']}",
            headers=staff_headers,
            json=bad_patch,
        )
        assert err.status_code == 422

    not_found_patch = client.patch(
        f"/api/v1/staff/engagement/campaigns/{uuid4()}",
        headers=staff_headers,
        json={"status": "paused"},
    )
    assert not_found_patch.status_code == 404
    assert not_found_patch.json()["error"]["code"] == "NOT_FOUND"

    not_found_audience = client.get(
        f"/api/v1/staff/engagement/campaigns/{uuid4()}/audience",
        headers=staff_headers,
    )
    assert not_found_audience.status_code == 404
    assert not_found_audience.json()["error"]["code"] == "NOT_FOUND"

    list_res = client.get("/api/v1/staff/engagement/campaigns", headers=staff_headers)
    assert list_res.status_code == 200
    assert {item["id"] for item in list_res.json()["items"]} == {paused_camp["id"], active_camp["id"]}


def test_audience_and_deliveries_are_scoped_to_assigned_clients(staff_api_client):
    client, session_factory, as_actor = staff_api_client
    client_1 = uuid4()
    client_2_unassigned = uuid4()
    client_3_early = uuid4()

    staff_a_id = uuid4()
    staff_a_headers = as_actor(staff_a_id, role="staff", assigned_clients=[client_1, client_3_early])
    staff_b_headers = as_actor(uuid4(), role="staff", assigned_clients=[])

    now_utc = datetime.now(timezone.utc)
    visit_15d = now_utc - timedelta(days=15)
    visit_20d = now_utc - timedelta(days=20)
    visit_8d = now_utc - timedelta(days=8)

    with session_factory() as db:
        campaign = Campaign(
            id=uuid4(),
            owner_id=staff_a_id,
            scope="assigned",
            name="14 дней без визита",
            status="active",
            absence_days_threshold=14,
            channels=["inbox", "email"],
            subject_template="Мы скучаем",
            body_template="Запишитесь на тренировку",
            action_path="/app/plans/current",
        )
        db.add(campaign)
        db.add_all([
            ActivitySummary(
                client_id=client_1,
                last_visit_id=uuid4(),
                last_visited_at=visit_15d,
                absence_period_key=make_period_key(visit_15d, uuid4()),
                risk_score=0.60,
                next_check_at=now_utc,
            ),
            ActivitySummary(
                client_id=client_2_unassigned,
                last_visit_id=uuid4(),
                last_visited_at=visit_20d,
                absence_period_key=make_period_key(visit_20d, uuid4()),
                risk_score=0.85,
                next_check_at=now_utc,
            ),
            ActivitySummary(
                client_id=client_3_early,
                last_visit_id=uuid4(),
                last_visited_at=visit_8d,
                absence_period_key=make_period_key(visit_8d, uuid4()),
                risk_score=0.55,
                next_check_at=now_utc,
            ),
            DeliveryPreference(
                client_id=client_1,
                inbox_enabled=True,
                email_enabled=True,
                email_address="c1@example.test",
            ),
        ])
        db.flush()

        m_c1_uncertain = Message(
            id=uuid4(),
            client_id=client_1,
            campaign_id=campaign.id,
            system_kind=None,
            channel="email",
            absence_period_key="p1",
            status="uncertain",
            subject="Мы скучаем",
            body="Запишитесь на тренировку",
            reason_code="ABSENCE_THRESHOLD_REACHED",
            created_at=now_utc - timedelta(minutes=10),
        )
        m_c1_return = Message(
            id=uuid4(),
            client_id=client_1,
            campaign_id=None,
            system_kind="return_plan_review",
            channel="inbox",
            absence_period_key="p2",
            status="sent",
            subject="С возвращением!",
            body="Проверьте план",
            action_path="/app/plans/current",
            reason_code="RETURN_AFTER_BREAK",
            sent_at=now_utc - timedelta(minutes=5),
            created_at=now_utc - timedelta(minutes=5),
        )
        m_c2_foreign = Message(
            id=uuid4(),
            client_id=client_2_unassigned,
            campaign_id=campaign.id,
            system_kind=None,
            channel="email",
            absence_period_key="p_foreign",
            status="failed",
            subject="Чужое сообщение",
            body="Не должно быть видно",
            reason_code="ABSENCE_THRESHOLD_REACHED",
            created_at=now_utc,
        )
        db.add_all([m_c1_uncertain, m_c1_return, m_c2_foreign])
        db.flush()
        db.add_all([
            DeliveryAttempt(
                id=uuid4(),
                message_id=m_c1_uncertain.id,
                channel="email",
                status="uncertain",
                error_message="SMTPServerDisconnected after DATA",
                attempted_at=now_utc - timedelta(minutes=9),
            ),
            DeliveryAttempt(
                id=uuid4(),
                message_id=m_c2_foreign.id,
                channel="email",
                status="failed",
                error_message="Foreign error",
                attempted_at=now_utc,
            ),
        ])
        db.commit()
        campaign_id = campaign.id
        m_c1_uncertain_id = m_c1_uncertain.id
        m_c1_return_id = m_c1_return.id

    # Audience preview for Staff A excludes client_2_unassigned
    aud_res = client.get(f"/api/v1/staff/engagement/campaigns/{campaign_id}/audience", headers=staff_a_headers)
    assert aud_res.status_code == 200
    aud_items = aud_res.json()["items"]
    assert [item["client_id"] for item in aud_items] == [str(client_1), str(client_3_early)]
    assert aud_items[0]["eligible"] is True
    assert aud_items[0]["early_signal"] is True
    assert aud_items[0]["reason_codes"] == ["ABSENCE_THRESHOLD_REACHED", "EARLY_OWL_SIGNAL"]
    assert aud_items[1]["eligible"] is False
    assert aud_items[1]["early_signal"] is True
    assert aud_items[1]["reason_codes"] == ["BELOW_THRESHOLD", "EARLY_OWL_SIGNAL"]

    # Audience preview for Staff B is restricted to their own campaigns
    aud_empty = client.get(f"/api/v1/staff/engagement/campaigns/{campaign_id}/audience", headers=staff_b_headers)
    assert aud_empty.status_code == 404

    # Deliveries for Staff A never include client_2_unassigned
    deliv_res = client.get("/api/v1/staff/engagement/deliveries", headers=staff_a_headers)
    assert deliv_res.status_code == 200
    deliv_body = deliv_res.json()
    assert deliv_body["has_more"] is False
    assert [item["id"] for item in deliv_body["items"]] == [str(m_c1_return_id), str(m_c1_uncertain_id)]
    assert deliv_body["items"][0]["campaign_name"] is None
    assert deliv_body["items"][0]["system_kind"] == "return_plan_review"
    assert deliv_body["items"][0]["attempts"] == []
    assert deliv_body["items"][1]["campaign_name"] == "14 дней без визита"
    assert len(deliv_body["items"][1]["attempts"]) == 1
    assert deliv_body["items"][1]["attempts"][0]["status"] == "uncertain"
    assert deliv_body["items"][1]["attempts"][0]["error_message"] == "SMTPServerDisconnected after DATA"

    # Filtering by assigned client_id returns only that client's deliveries
    assigned_filter = client.get(
        f"/api/v1/staff/engagement/deliveries?client_id={client_1}",
        headers=staff_a_headers,
    )
    assert assigned_filter.status_code == 200
    assert [item["id"] for item in assigned_filter.json()["items"]] == [str(m_c1_return_id), str(m_c1_uncertain_id)]

    # Filtering by unassigned client_id returns empty items without leaking data
    leaked_filter = client.get(
        f"/api/v1/staff/engagement/deliveries?client_id={client_2_unassigned}",
        headers=staff_a_headers,
    )
    assert leaked_filter.status_code == 200
    assert leaked_filter.json() == {"items": [], "has_more": False}

    # Filtering by campaign_id + status + pagination works properly
    filtered_res = client.get(
        f"/api/v1/staff/engagement/deliveries?campaign_id={campaign_id}&status=uncertain",
        headers=staff_a_headers,
    )
    assert filtered_res.status_code == 200
    assert [item["id"] for item in filtered_res.json()["items"]] == [str(m_c1_uncertain_id)]

    page1 = client.get("/api/v1/staff/engagement/deliveries?limit=1&offset=0", headers=staff_a_headers)
    assert page1.status_code == 200
    assert page1.json()["has_more"] is True
    assert [item["id"] for item in page1.json()["items"]] == [str(m_c1_return_id)]

    page2 = client.get("/api/v1/staff/engagement/deliveries?limit=1&offset=1", headers=staff_a_headers)
    assert page2.status_code == 200
    assert page2.json()["has_more"] is False
    assert [item["id"] for item in page2.json()["items"]] == [str(m_c1_uncertain_id)]

    # Staff B with no assigned clients sees empty deliveries
    deliv_empty = client.get("/api/v1/staff/engagement/deliveries", headers=staff_b_headers)
    assert deliv_empty.status_code == 200
    assert deliv_empty.json() == {"items": [], "has_more": False}


def test_patch_adding_channel_pulls_next_check_forward_and_preserves_already_due(staff_api_client):
    client, session_factory, as_actor = staff_api_client
    staff_headers = as_actor(uuid4(), role="staff")
    now = datetime.now(timezone.utc)
    past_due = now - timedelta(hours=3)
    future_due = now + timedelta(days=2)
    client_future = uuid4()
    client_past = uuid4()

    created = client.post(
        "/api/v1/staff/engagement/campaigns",
        headers=staff_headers,
        json={
            "name": "Кампания только кабинет",
            "status": "active",
            "absence_days_threshold": 14,
            "channels": ["inbox"],
            "subject_template": "Возвращайтесь",
            "body_template": "Текст",
        },
    )
    assert created.status_code == 201
    campaign_id = created.json()["id"]

    with session_factory() as db:
        db.add_all([
            ActivitySummary(
                client_id=client_future,
                last_visit_id=uuid4(),
                last_visited_at=now - timedelta(days=15),
                absence_period_key="p-future",
                next_check_at=future_due,
            ),
            ActivitySummary(
                client_id=client_past,
                last_visit_id=uuid4(),
                last_visited_at=now - timedelta(days=15),
                absence_period_key="p-past",
                next_check_at=past_due,
            ),
        ])
        db.commit()

    patched = client.patch(
        f"/api/v1/staff/engagement/campaigns/{campaign_id}",
        headers=staff_headers,
        json={"channels": ["inbox", "email"]},
    )
    assert patched.status_code == 200
    assert patched.json()["channels"] == ["inbox", "email"]

    with session_factory() as db:
        s_future = db.get(ActivitySummary, client_future)
        s_past = db.get(ActivitySummary, client_past)
        assert ensure_utc(s_future.next_check_at) <= datetime.now(timezone.utc) + timedelta(seconds=2)
        assert ensure_utc(s_future.next_check_at) < future_due
        # Already-due row was NOT modified by WHERE next_check_at > now_utc
        assert ensure_utc(s_past.next_check_at) == past_due


def test_campaign_scope_preview_matches_queue(staff_api_client):
    web, factory, as_actor = staff_api_client
    a, b = uuid4(), uuid4()
    staff_id, outsider_id = uuid4(), uuid4()
    staff = as_actor(staff_id, assigned_clients=[a])
    outsider = as_actor(outsider_id, assigned_clients=[b])
    now = datetime.now(timezone.utc)
    with factory.begin() as db:
        for cid in (a, b):
            db.add(ActivitySummary(client_id=cid, last_visit_id=uuid4(),
                                   last_visited_at=now-timedelta(days=20), absence_period_key=str(uuid4()),
                                   next_check_at=now))
    path = '/api/v1/staff/engagement/campaigns'
    data = {'name': 'Staff campaign', 'channels': ['inbox'], 'subject_template': 'Subject', 'body_template': 'Body'}
    created = web.post(path, headers=staff, json=data)
    assert created.status_code == 201
    campaign_id = created.json()['id']
    preview = web.get(f'{path}/{campaign_id}/audience', headers=staff)
    assert {row['client_id'] for row in preview.json()['items']} == {str(a)}
    with factory() as db:
        created_ids = queue_due_campaign_messages(db, now=now)
        assert {db.get(Message, mid).client_id for mid in created_ids} == {a}
    assert created.json()['scope'] == 'assigned'
    assert created.json()['owner_id'] == str(staff_id)
    assert web.get(path, headers=outsider).json() == {'items': []}
    assert web.patch(f'{path}/{campaign_id}', headers=outsider, json={'status': 'paused'}).status_code == 404
    assert web.get(f'{path}/{campaign_id}/audience', headers=outsider).status_code == 404
    assert web.post(path, headers=staff, json=data | {'scope': 'club'}).status_code == 403


def test_admin_club_campaign_allows_active_clients(staff_api_client):
    web, factory, as_actor = staff_api_client
    a, b, inactive = uuid4(), uuid4(), uuid4()
    admin_id = uuid4()
    admin = as_actor(admin_id, role='admin', assigned_clients=[a, b])
    now = datetime.now(timezone.utc)
    with factory.begin() as db:
        for cid in (a, b, inactive):
            db.add(ActivitySummary(client_id=cid, last_visit_id=uuid4(),
                                   last_visited_at=now-timedelta(days=20), absence_period_key=str(uuid4()),
                                   next_check_at=now))
    path = '/api/v1/staff/engagement/campaigns'
    data = {'name': 'Club campaign', 'channels': ['inbox'], 'subject_template': 'Subject', 'body_template': 'Body'}
    assert web.post(path, headers=admin, json=data).status_code == 403
    response = web.post(path, headers=admin, json=data | {'scope': 'club'})
    assert response.status_code == 201
    assert response.json()['owner_id'] == str(admin_id)
    cid = response.json()['id']
    preview = web.get(f'{path}/{cid}/audience', headers=admin)
    assert {item['client_id'] for item in preview.json()['items']} == {str(a), str(b)}
    with factory() as db:
        ids = queue_due_campaign_messages(db, now=now)
        assert {db.get(Message, mid).client_id for mid in ids} == {a, b}


def test_legacy_campaign_requires_explicit_admin_adoption(staff_api_client):
    web, factory, as_actor = staff_api_client
    owner_id = uuid4()
    staff = as_actor(owner_id)
    admin = as_actor(uuid4(), role='admin')
    with factory.begin() as db:
        campaign = Campaign(name='Legacy', status='paused', scope='legacy',
                            pause_reason='LEGACY_SCOPE_UNASSIGNED', channels=['inbox'],
                            subject_template='Subject', body_template='Body')
        db.add(campaign)
        db.flush()
        message = Message(campaign_id=campaign.id, client_id=uuid4(), channel='inbox',
                          absence_period_key='unknown-owner', status='queued', subject='Old', body='Old',
                          reason_code='ABSENCE_THRESHOLD_REACHED')
        db.add(message)
        db.flush()
        cid, mid = campaign.id, message.id
    path = '/api/v1/staff/engagement/campaigns'
    assert web.get(path, headers=staff).json() == {'items': []}
    assert web.get(path, headers=admin).json()['items'][0]['pause_reason'] == 'LEGACY_SCOPE_UNASSIGNED'
    assert web.patch(f'{path}/{cid}', headers=admin, json={'status': 'active'}).status_code == 403
    data = {'scope': 'assigned', 'owner_id': str(owner_id), 'status': 'active'}
    assert web.patch(f'{path}/{cid}', headers=staff, json=data).status_code == 404
    assert web.patch(f'{path}/{cid}', headers=admin, json=data | {'scope': 'club'}).status_code == 403
    result = web.patch(f'{path}/{cid}', headers=admin, json=data)
    assert result.status_code == 200 and result.json()['scope'] == 'assigned'
    assert result.json()['pause_reason'] is None
    assert web.get(path, headers=staff).json()['items'][0]['id'] == str(cid)
    with factory() as db:
        assert db.get(Message, mid).status == 'cancelled'
        assert db.get(Message, mid).cancel_reason == 'SCOPE_REVOKED'


def test_campaign_action_path_rejects_external_or_protocol_relative_urls(staff_api_client):
    web, _, as_actor = staff_api_client
    headers = as_actor(uuid4())
    base = {
        "name": "Safe path test",
        "absence_days_threshold": 14,
        "channels": ["inbox"],
        "subject_template": "Заголовок",
        "body_template": "Текст напоминания",
    }
    for bad in ("//evil.example/phish", "https://evil.example/phish", "javascript:alert(1)", "app/plans", "/app /bad"):
        response = web.post("/api/v1/staff/engagement/campaigns", headers=headers, json={**base, "action_path": bad})
        assert response.status_code == 422, f"Expected 422 for {bad!r}, got {response.status_code}"
    ok = web.post("/api/v1/staff/engagement/campaigns", headers=headers, json={**base, "action_path": "/app/plans/current"})
    assert ok.status_code == 201 and ok.json()["action_path"] == "/app/plans/current"


def test_campaign_subject_template_rejects_crlf(staff_api_client):
    web, _, as_actor = staff_api_client
    headers = as_actor(uuid4())
    base = {
        "name": "Header safety test",
        "absence_days_threshold": 14,
        "channels": ["email"],
        "body_template": "Текст напоминания",
    }
    for bad_subject in ("Привет\nBcc: evil@example.com", "Привет\r\nЗаголовок"):
        resp = web.post("/api/v1/staff/engagement/campaigns", headers=headers, json={**base, "subject_template": bad_subject})
        assert resp.status_code == 422, f"Expected 422 for {bad_subject!r}, got {resp.status_code}"
    created = web.post("/api/v1/staff/engagement/campaigns", headers=headers, json={**base, "subject_template": "Нормальная тема"})
    assert created.status_code == 201
    cid = created.json()["id"]
    patched = web.patch(f"/api/v1/staff/engagement/campaigns/{cid}", headers=headers, json={"subject_template": "Сломанная\nтема"})
    assert patched.status_code == 422
