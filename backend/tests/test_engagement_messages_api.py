from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool

from backend.common import COOKIE, application
from backend.engagement import db as engagement_db
from backend.engagement.clock import ensure_utc
from backend.engagement.messages_api import router
from backend.engagement.models import DeliveryPreference, Message


@pytest.fixture
def engagement_session():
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
def api_client(engagement_session, monkeypatch):
    monkeypatch.setenv("CLIENTS_URL", "http://clients.internal")
    monkeypatch.setenv("SERVICE_KEY", "test-service-key")

    sessions: dict[str, tuple[UUID, str]] = {}

    def _mock_clients_get(url, headers=None, cookies=None, timeout=None):
        assert url == "http://clients.internal/internal/v1/auth/session"
        token = (cookies or {}).get(COOKIE)
        if not token or token not in sessions:
            return httpx.Response(401, json={"error": "unauthenticated"}, request=httpx.Request("GET", url))
        actor_id, role = sessions[token]
        return httpx.Response(
            200,
            json={"client_id": str(actor_id), "role": role},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr("backend.auth_client.httpx.get", _mock_clients_get)

    app = application()
    app.include_router(router)

    def _override_db():
        with engagement_session() as session:
            yield session

    app.dependency_overrides[engagement_db.database] = _override_db
    client = TestClient(app)

    def _as_actor(actor_id: UUID, role: str = "client") -> dict[str, str]:
        token = f"tok-{uuid4()}"
        sessions[token] = (actor_id, role)
        return {"Cookie": f"{COOKIE}={token}"}

    return client, engagement_session, _as_actor


def _seed_message(
    db,
    *,
    client_id: UUID,
    channel: str = "inbox",
    status: str = "sent",
    subject: str = "Напоминание",
    body: str = "Ждем вас на тренировке",
    action_path: str | None = "/app/plans/current",
    reason_code: str = "ABSENCE_THRESHOLD_REACHED",
    read_at: datetime | None = None,
    sent_at: datetime | None = None,
    created_at: datetime | None = None,
    absence_period_key: str | None = None,
) -> Message:
    ts = created_at or datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    msg = Message(
        id=uuid4(),
        client_id=client_id,
        campaign_id=None,
        system_kind=f"sys_{uuid4().hex[:8]}" if status == "sent" else None,
        channel=channel,
        absence_period_key=absence_period_key or f"period-{uuid4()}",
        status=status,
        subject=subject,
        body=body,
        action_path=action_path,
        reason_code=reason_code,
        read_at=read_at,
        sent_at=sent_at,
        created_at=ts,
    )
    db.add(msg)
    db.commit()
    return msg


def test_client_sees_only_own_sent_inbox_messages(api_client):
    client, session_factory, as_actor = api_client
    client_a = uuid4()
    client_b = uuid4()
    client_c = uuid4()

    t1 = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)

    with session_factory() as db:
        m_oldest_read = _seed_message(
            db,
            client_id=client_a,
            channel="inbox",
            status="sent",
            subject="Oldest read",
            read_at=t1 + timedelta(hours=1),
            sent_at=t1,
            created_at=t1,
        )
        m_middle_unread = _seed_message(
            db,
            client_id=client_a,
            channel="inbox",
            status="sent",
            subject="Middle unread",
            reason_code="RETURN_AFTER_BREAK",
            sent_at=t2,
            created_at=t2,
        )
        m_newest_unread = _seed_message(
            db,
            client_id=client_a,
            channel="inbox",
            status="sent",
            subject="Newest unread",
            action_path=None,
            sent_at=t3,
            created_at=t3,
        )
        # Non-sent or non-inbox messages for Client A must be excluded
        _seed_message(db, client_id=client_a, channel="inbox", status="queued", subject="Queued", created_at=t3)
        _seed_message(db, client_id=client_a, channel="inbox", status="cancelled", subject="Cancelled", created_at=t3)
        _seed_message(db, client_id=client_a, channel="inbox", status="failed", subject="Failed", created_at=t3)
        _seed_message(db, client_id=client_a, channel="email", status="sent", subject="Email", sent_at=t3, created_at=t3)
        _seed_message(db, client_id=client_a, channel="email", status="uncertain", subject="Uncertain", created_at=t3)
        # Other client's sent inbox message must be excluded
        _seed_message(
            db,
            client_id=client_b,
            channel="inbox",
            status="sent",
            subject="Client B",
            sent_at=t3,
            created_at=t3,
        )
        # Client C has only queued and email messages -> no inbox history
        _seed_message(db, client_id=client_c, channel="inbox", status="queued", subject="C queued", created_at=t3)
        _seed_message(db, client_id=client_c, channel="email", status="sent", subject="C email", sent_at=t3)

    res_a = client.get("/api/v1/messages", headers=as_actor(client_a))
    assert res_a.status_code == 200
    body_a = res_a.json()
    assert body_a["unread_count"] == 2
    assert body_a["has_history"] is True
    assert [item["id"] for item in body_a["items"]] == [
        str(m_newest_unread.id),
        str(m_middle_unread.id),
        str(m_oldest_read.id),
    ]
    newest_item = body_a["items"][0]
    assert newest_item["subject"] == "Newest unread"
    assert newest_item["body"] == "Ждем вас на тренировке"
    assert newest_item["action_path"] is None
    assert newest_item["reason_code"] == "ABSENCE_THRESHOLD_REACHED"
    assert newest_item["read_at"] is None
    assert newest_item["sent_at"] is not None
    assert newest_item["created_at"] is not None

    res_c = client.get("/api/v1/messages", headers=as_actor(client_c))
    assert res_c.status_code == 200
    assert res_c.json() == {"items": [], "unread_count": 0, "has_history": False}


def test_mark_read_rejects_other_client_message_with_404(api_client):
    client, session_factory, as_actor = api_client
    client_a = uuid4()
    client_b = uuid4()
    t1 = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)

    with session_factory() as db:
        own_sent = _seed_message(db, client_id=client_a, channel="inbox", status="sent", sent_at=t1, created_at=t1)
        own_queued = _seed_message(db, client_id=client_a, channel="inbox", status="queued", created_at=t1)
        own_email = _seed_message(db, client_id=client_a, channel="email", status="sent", sent_at=t1, created_at=t1)
        foreign_msg = _seed_message(db, client_id=client_b, channel="inbox", status="sent", sent_at=t1, created_at=t1)

    headers_a = as_actor(client_a)

    # Foreign message -> 404 NOT_FOUND and remains unread
    foreign_resp = client.post(f"/api/v1/messages/{foreign_msg.id}/read", headers=headers_a)
    assert foreign_resp.status_code == 404
    assert foreign_resp.json()["error"]["code"] == "NOT_FOUND"

    # Nonexistent / queued / email messages -> 404 NOT_FOUND
    for forbidden_id in (uuid4(), own_queued.id, own_email.id):
        resp = client.post(f"/api/v1/messages/{forbidden_id}/read", headers=headers_a)
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    with session_factory() as db:
        assert db.get(Message, foreign_msg.id).read_at is None

    # Own sent inbox message -> 200 and sets read_at idempotently
    first_read = client.post(f"/api/v1/messages/{own_sent.id}/read", headers=headers_a)
    assert first_read.status_code == 200
    first_read_at = first_read.json()["read_at"]
    assert first_read_at is not None

    second_read = client.post(f"/api/v1/messages/{own_sent.id}/read", headers=headers_a)
    assert second_read.status_code == 200
    assert second_read.json()["read_at"] == first_read_at

    list_after = client.get("/api/v1/messages", headers=headers_a)
    assert list_after.status_code == 200
    assert list_after.json()["unread_count"] == 0
    assert list_after.json()["has_history"] is True


def test_preferences_default_and_validation(api_client):
    client, session_factory, as_actor = api_client
    client_id = uuid4()
    headers = as_actor(client_id)

    # Default when no DB row exists
    initial = client.get("/api/v1/messages/preferences", headers=headers)
    assert initial.status_code == 200
    assert initial.json() == {"inbox_enabled": True, "email_enabled": False, "email_address": None}

    # Extra unknown field forbidden
    extra = client.put(
        "/api/v1/messages/preferences",
        headers=headers,
        json={"inbox_enabled": True, "email_enabled": False, "email_address": None, "unexpected": True},
    )
    assert extra.status_code == 422
    assert extra.json()["error"]["code"] == "INVALID_INPUT"

    # email_enabled=True requires valid email_address
    for bad_email in (None, "", "   ", "not-an-email", "user@localhost", "user@.com", "a b@example.com"):
        bad_res = client.put(
            "/api/v1/messages/preferences",
            headers=headers,
            json={"inbox_enabled": True, "email_enabled": True, "email_address": bad_email},
        )
        assert bad_res.status_code == 422, f"Expected 422 for {bad_email!r}"
        payload = bad_res.json()
        assert payload["error"]["code"] == "INVALID_INPUT"
        assert payload["error"]["field_errors"] == [{"field": "email_address", "code": "INVALID_EMAIL"}]

    # Non-empty invalid email is also rejected when email_enabled=False
    bad_disabled = client.put(
        "/api/v1/messages/preferences",
        headers=headers,
        json={"inbox_enabled": True, "email_enabled": False, "email_address": "invalid"},
    )
    assert bad_disabled.status_code == 422
    assert bad_disabled.json()["error"]["field_errors"] == [{"field": "email_address", "code": "INVALID_EMAIL"}]

    # Whitespace email with email_enabled=False normalizes to None
    disabled_blank = client.put(
        "/api/v1/messages/preferences",
        headers=headers,
        json={"inbox_enabled": False, "email_enabled": False, "email_address": "   "},
    )
    assert disabled_blank.status_code == 200
    assert disabled_blank.json() == {"inbox_enabled": False, "email_enabled": False, "email_address": None}

    # Valid email with surrounding whitespace trims, persists, and updates on conflict
    saved = client.put(
        "/api/v1/messages/preferences",
        headers=headers,
        json={"inbox_enabled": True, "email_enabled": True, "email_address": "  client.one@example.com  "},
    )
    assert saved.status_code == 200
    assert saved.json() == {
        "inbox_enabled": True,
        "email_enabled": True,
        "email_address": "client.one@example.com",
    }

    fetched = client.get("/api/v1/messages/preferences", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json() == saved.json()

    # Upsert updates existing row again
    updated = client.put(
        "/api/v1/messages/preferences",
        headers=headers,
        json={"inbox_enabled": True, "email_enabled": False, "email_address": "client.two@example.org"},
    )
    assert updated.status_code == 200
    assert updated.json() == {
        "inbox_enabled": True,
        "email_enabled": False,
        "email_address": "client.two@example.org",
    }

    with session_factory() as db:
        row = db.get(DeliveryPreference, client_id)
        assert row is not None
        assert row.inbox_enabled is True
        assert row.email_enabled is False
        assert row.email_address == "client.two@example.org"
        assert ensure_utc(row.updated_at).tzinfo == timezone.utc


def test_messages_endpoints_require_client_session(api_client):
    client, _session_factory, as_actor = api_client
    staff_headers = as_actor(uuid4(), role="staff")
    msg_id = uuid4()

    requests = [
        ("GET", "/api/v1/messages", None),
        ("POST", f"/api/v1/messages/{msg_id}/read", None),
        ("GET", "/api/v1/messages/preferences", None),
        ("PUT", "/api/v1/messages/preferences", {"inbox_enabled": True, "email_enabled": False, "email_address": None}),
    ]
    for method, path, body in requests:
        unauth = client.request(method, path, json=body)
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "UNAUTHENTICATED"

        forbidden = client.request(method, path, headers=staff_headers, json=body)
        assert forbidden.status_code == 403
        assert forbidden.json()["error"]["code"] == "FORBIDDEN"


def test_preferences_rejects_non_bool_and_overlong_email(api_client):
    client, _session_factory, as_actor = api_client
    headers = as_actor(uuid4(), role="client")

    non_bool = client.put(
        "/api/v1/messages/preferences",
        headers=headers,
        json={"inbox_enabled": "true", "email_enabled": False, "email_address": None},
    )
    assert non_bool.status_code == 422

    overlong = client.put(
        "/api/v1/messages/preferences",
        headers=headers,
        json={"inbox_enabled": True, "email_enabled": True, "email_address": f"{'a' * 245}@example.com"},
    )
    assert overlong.status_code == 422
    assert overlong.json()["error"]["code"] == "INVALID_INPUT"
