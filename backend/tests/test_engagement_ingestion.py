from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from backend.common import application
from backend.engagement import db as engagement_db
from backend.engagement.clock import (
    absence_days,
    club_tz,
    ensure_utc,
    make_period_key,
    next_midnight_utc,
    utc_now,
)
from backend.engagement.ingestion import VisitConfirmedEvent, ingest_visit_confirmed, router
from backend.engagement.models import (
    ActivitySummary,
    Campaign,
    DeliveryAttempt,
    DeliveryPreference,
    Message,
    ProcessedEvent,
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


def _make_campaign(db) -> Campaign:
    campaign = Campaign(
        id=uuid4(),
        owner_id=uuid4(),
        scope="club",
        name="14-day absence check-in",
        status="active",
        absence_days_threshold=14,
        channels=["inbox", "email"],
        subject_template="Мы скучаем по вашим тренировкам",
        body_template="Запишитесь на тренировку на этой неделе.",
        action_path="/app/plans/current",
    )
    db.add(campaign)
    db.commit()
    return campaign


def test_clock_helpers_and_sqlite_naive_normalization(monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Asia/Novosibirsk")
    assert str(club_tz()) == "Asia/Novosibirsk"

    fixed = datetime(2026, 12, 1, 18, 0, tzinfo=timezone(timedelta(hours=7)))
    assert utc_now(fixed) == datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc)

    naive_utc = datetime(2026, 12, 1, 11, 0)
    assert ensure_utc(naive_utc) == datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc)

    # 2026-12-01 18:00 +07:00 -> 2026-12-01 local; 2026-12-07 23:59 +07:00 is 6 calendar days.
    before_seven = datetime(2026, 12, 7, 16, 59, tzinfo=timezone.utc)
    exact_seven = datetime(2026, 12, 7, 17, 0, tzinfo=timezone.utc)
    assert absence_days(naive_utc, before_seven) == 6
    assert absence_days(naive_utc, exact_seven) == 7

    assert next_midnight_utc(1, fixed) == datetime(2026, 12, 1, 17, 0, tzinfo=timezone.utc)
    assert next_midnight_utc(7, naive_utc) == exact_seven

    vid = uuid4()
    assert make_period_key(fixed, vid) == f"2026-12-01T11:00:00+00:00:{vid}"

    with pytest.raises(ValueError):
        VisitConfirmedEvent(event_id=uuid4(), client_id=uuid4(), visit_id=vid, occurred_at=naive_utc)


def test_ingest_visit_creates_summary_and_records_event(engagement_session):
    client_id = uuid4()
    visit_id = uuid4()
    event_id = uuid4()
    occurred_at = datetime(2026, 12, 1, 18, 0, tzinfo=timezone(timedelta(hours=7)))
    now = datetime(2026, 12, 1, 11, 5, tzinfo=timezone.utc)

    with engagement_session() as db:
        result = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(
                event_id=event_id,
                client_id=client_id,
                visit_id=visit_id,
                occurred_at=occurred_at,
            ),
            has_plan_lookup=lambda _cid: True,
            now=now,
        )

    assert result.status == "processed"
    assert result.cancelled_count == 0
    assert result.return_prompt_created is False

    with engagement_session() as db:
        recorded = db.get(ProcessedEvent, event_id)
        summary = db.get(ActivitySummary, client_id)
        assert recorded is not None
        assert recorded.event_type == "visit.confirmed"
        assert ensure_utc(recorded.processed_at) == now
        assert summary is not None
        assert summary.last_visit_id == visit_id
        assert ensure_utc(summary.last_visited_at) == datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc)
        assert summary.absence_period_key == make_period_key(occurred_at, visit_id)
        assert ensure_utc(summary.next_check_at) == next_midnight_utc(1, occurred_at)

        indexes = {idx["name"] for idx in inspect(db.get_bind()).get_indexes("activity_summaries")}
        assert "ix_activity_summaries_next_check" in indexes


def test_duplicate_event_id_is_idempotent(engagement_session):
    client_id = uuid4()
    visit_id = uuid4()
    event_id = uuid4()
    occurred_at = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

    payload = VisitConfirmedEvent(
        event_id=event_id,
        client_id=client_id,
        visit_id=visit_id,
        occurred_at=occurred_at,
    )
    with engagement_session() as db:
        first = ingest_visit_confirmed(db, payload, has_plan_lookup=lambda _cid: False)
        second = ingest_visit_confirmed(db, payload, has_plan_lookup=lambda _cid: False)

    assert first.status == "processed"
    assert second.status == "duplicate"
    assert second.cancelled_count == 0
    assert second.return_prompt_created is False

    with engagement_session() as db:
        assert len(db.scalars(select(ProcessedEvent)).all()) == 1
        assert len(db.scalars(select(ActivitySummary)).all()) == 1


def test_late_out_of_order_visit_does_not_rollback_or_resurrect_cancelled(engagement_session):
    client_id = uuid4()
    v1 = uuid4()
    v2 = uuid4()
    v_late = uuid4()
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t_late = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)

    with engagement_session() as db:
        campaign = _make_campaign(db)
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=v1, occurred_at=t1),
            has_plan_lookup=lambda _cid: False,
        )
        period_1_key = make_period_key(t1, v1)
        queued_msg = Message(
            id=uuid4(),
            client_id=client_id,
            campaign_id=campaign.id,
            system_kind=None,
            channel="inbox",
            absence_period_key=period_1_key,
            status="queued",
            subject="Напоминание",
            body="Ждем вас в клубе",
            action_path="/app/plans/current",
            reason_code="CAMPAIGN_THRESHOLD",
        )
        db.add(queued_msg)
        db.commit()
        queued_msg_id = queued_msg.id

        newer = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=v2, occurred_at=t2),
            has_plan_lookup=lambda _cid: False,
        )
        assert newer.cancelled_count == 1

        late_event_id = uuid4()
        late = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=late_event_id, client_id=client_id, visit_id=v_late, occurred_at=t_late),
            has_plan_lookup=lambda _cid: True,
        )
        same_ts = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t2),
            has_plan_lookup=lambda _cid: True,
        )

    assert late.status == "processed"
    assert late.cancelled_count == 0
    assert late.return_prompt_created is False
    assert same_ts.status == "processed"
    assert same_ts.cancelled_count == 0
    assert same_ts.return_prompt_created is False

    with engagement_session() as db:
        summary = db.get(ActivitySummary, client_id)
        assert summary is not None
        assert summary.last_visit_id == v2
        assert ensure_utc(summary.last_visited_at) == t2
        assert summary.absence_period_key == make_period_key(t2, v2)
        assert ensure_utc(summary.next_check_at) == next_midnight_utc(1, t2)

        msg = db.get(Message, queued_msg_id)
        assert msg is not None
        assert msg.status == "cancelled"
        assert msg.cancel_reason == "RETURN_VISIT_CONFIRMED"
        assert db.get(ProcessedEvent, late_event_id) is not None
        assert db.scalars(select(Message).where(Message.system_kind == "return_plan_review")).all() == []


def test_newer_visit_cancels_queued_messages_and_preserves_sent_history(engagement_session):
    client_id = uuid4()
    other_client_id = uuid4()
    v1 = uuid4()
    v2 = uuid4()
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)

    with engagement_session() as db:
        campaign = _make_campaign(db)
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=v1, occurred_at=t1),
            has_plan_lookup=lambda _cid: False,
        )
        old_key = make_period_key(t1, v1)
        queued_email = Message(
            id=uuid4(),
            client_id=client_id,
            campaign_id=campaign.id,
            channel="email",
            absence_period_key=old_key,
            status="queued",
            subject="S1",
            body="B1",
            reason_code="CAMPAIGN_THRESHOLD",
        )
        sent_inbox = Message(
            id=uuid4(),
            client_id=client_id,
            campaign_id=campaign.id,
            channel="inbox",
            absence_period_key=old_key,
            status="sent",
            subject="S2",
            body="B2",
            reason_code="CAMPAIGN_THRESHOLD",
            sent_at=t1 + timedelta(days=2),
        )
        uncertain_email = Message(
            id=uuid4(),
            client_id=client_id,
            campaign_id=campaign.id,
            channel="email",
            absence_period_key="other-old-key",
            status="uncertain",
            subject="S3",
            body="B3",
            reason_code="CAMPAIGN_THRESHOLD",
        )
        other_client_queued = Message(
            id=uuid4(),
            client_id=other_client_id,
            campaign_id=campaign.id,
            channel="inbox",
            absence_period_key="foreign-key",
            status="queued",
            subject="S4",
            body="B4",
            reason_code="CAMPAIGN_THRESHOLD",
        )
        db.add_all([queued_email, sent_inbox, uncertain_email, other_client_queued])
        db.commit()
        ids = (queued_email.id, sent_inbox.id, uncertain_email.id, other_client_queued.id)

        res = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=v2, occurred_at=t2),
            has_plan_lookup=lambda _cid: False,
        )

    assert res.status == "processed"
    assert res.cancelled_count == 1
    assert res.return_prompt_created is False

    with engagement_session() as db:
        q_row, s_row, u_row, o_row = [db.get(Message, mid) for mid in ids]
        assert q_row.status == "cancelled"
        assert q_row.cancel_reason == "RETURN_VISIT_CONFIRMED"
        assert s_row.status == "sent"
        assert s_row.cancel_reason is None
        assert u_row.status == "uncertain"
        assert o_row.status == "queued"


def test_return_after_break_with_active_plan_creates_plan_review_message(engagement_session, monkeypatch):
    t1 = datetime(2026, 12, 1, 18, 0, tzinfo=timezone(timedelta(hours=7)))
    t_under = datetime(2026, 12, 7, 23, 59, tzinfo=timezone(timedelta(hours=7)))  # 6 calendar days
    t_exact = datetime(2026, 12, 8, 0, 5, tzinfo=timezone(timedelta(hours=7)))   # 7 calendar days
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)

    # Case 1: >= 7 days and has_plan_lookup=True -> creates 1 inbox message
    c1 = uuid4()
    v1_a, v1_b = uuid4(), uuid4()
    with engagement_session() as db:
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=c1, visit_id=v1_a, occurred_at=t1),
            has_plan_lookup=lambda _cid: True,
        )
        res = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=c1, visit_id=v1_b, occurred_at=t_exact),
            has_plan_lookup=lambda cid: cid == c1,
            now=now,
        )
    assert res.status == "processed"
    assert res.return_prompt_created is True

    with engagement_session() as db:
        msgs = db.scalars(select(Message).where(Message.client_id == c1)).all()
        assert len(msgs) == 1
        msg = msgs[0]
        assert msg.campaign_id is None
        assert msg.system_kind == "return_plan_review"
        assert msg.channel == "inbox"
        assert msg.absence_period_key == make_period_key(t_exact, v1_b)
        assert msg.status == "sent"
        assert ensure_utc(msg.sent_at) == now
        assert msg.action_path == "/app/plans/current"
        assert msg.reason_code == "RETURN_AFTER_BREAK"

    # Case 2: >= 7 days and has_plan_lookup=False -> creates none
    c2 = uuid4()
    with engagement_session() as db:
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=c2, visit_id=uuid4(), occurred_at=t1),
            has_plan_lookup=lambda _cid: False,
        )
        res_no_plan = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=c2, visit_id=uuid4(), occurred_at=t_exact),
            has_plan_lookup=lambda _cid: False,
            now=now,
        )
        assert res_no_plan.return_prompt_created is False
        assert db.scalars(select(Message).where(Message.client_id == c2)).all() == []

    # Case 3: < 7 calendar days and has_plan_lookup=True -> creates none
    c3 = uuid4()
    with engagement_session() as db:
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=c3, visit_id=uuid4(), occurred_at=t1),
            has_plan_lookup=lambda _cid: True,
        )
        res_short = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=c3, visit_id=uuid4(), occurred_at=t_under),
            has_plan_lookup=lambda _cid: True,
            now=now,
        )
        assert res_short.return_prompt_created is False
        assert db.scalars(select(Message).where(Message.client_id == c3)).all() == []

    # Case 4: RETURN_BREAK_DAYS env override respected
    monkeypatch.setenv("RETURN_BREAK_DAYS", "6")
    c4 = uuid4()
    with engagement_session() as db:
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=c4, visit_id=uuid4(), occurred_at=t1),
            has_plan_lookup=lambda _cid: True,
        )
        res_env = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=c4, visit_id=uuid4(), occurred_at=t_under),
            has_plan_lookup=lambda _cid: True,
            now=now,
        )
        assert res_env.return_prompt_created is True


def test_http_endpoint_auth_validation_and_training_fallback(engagement_session, monkeypatch):
    monkeypatch.setenv("SERVICE_KEY", "test-service-key")
    monkeypatch.setenv("TRAINING_URL", "http://training.internal")

    app = application()
    app.include_router(router)

    def _override_db():
        with engagement_session() as session:
            yield session

    app.dependency_overrides[engagement_db.database] = _override_db
    client = TestClient(app)

    client_id = str(uuid4())
    event_id_1 = str(uuid4())
    visit_id_1 = str(uuid4())

    # 403 when X-Service-Key is missing or wrong
    unauth = client.post(
        "/internal/v1/events/visit-confirmed",
        json={
            "event_id": event_id_1,
            "client_id": client_id,
            "visit_id": visit_id_1,
            "occurred_at": "2026-12-01T18:00:00+07:00",
        },
    )
    assert unauth.status_code == 403

    # 422 when occurred_at has no offset
    bad_ts = client.post(
        "/internal/v1/events/visit-confirmed",
        headers={"X-Service-Key": "test-service-key"},
        json={
            "event_id": event_id_1,
            "client_id": client_id,
            "visit_id": visit_id_1,
            "occurred_at": "2026-12-01T18:00:00",
        },
    )
    assert bad_ts.status_code == 422

    # First visit succeeds
    first = client.post(
        "/internal/v1/events/visit-confirmed",
        headers={"X-Service-Key": "test-service-key"},
        json={
            "event_id": event_id_1,
            "client_id": client_id,
            "visit_id": visit_id_1,
            "occurred_at": "2026-12-01T18:00:00+07:00",
        },
    )
    assert first.status_code == 200
    assert first.json() == {"status": "processed", "cancelled_count": 0, "return_prompt_created": False}

    # Replay returns duplicate
    replay = client.post(
        "/internal/v1/events/visit-confirmed",
        headers={"X-Service-Key": "test-service-key"},
        json={
            "event_id": event_id_1,
            "client_id": client_id,
            "visit_id": visit_id_1,
            "occurred_at": "2026-12-01T18:00:00+07:00",
        },
    )
    assert replay.status_code == 200
    assert replay.json() == {"status": "duplicate", "cancelled_count": 0, "return_prompt_created": False}

    # Return visit after 8 days when Training returns 503: visit ingestion still succeeds cleanly
    def _failing_get(*_args, **_kwargs):
        raise httpx.ConnectError("training unavailable")

    monkeypatch.setattr("backend.engagement.ingestion.httpx.get", _failing_get)
    second = client.post(
        "/internal/v1/events/visit-confirmed",
        headers={"X-Service-Key": "test-service-key"},
        json={
            "event_id": str(uuid4()),
            "client_id": client_id,
            "visit_id": str(uuid4()),
            "occurred_at": "2026-12-09T18:00:00+07:00",
        },
    )
    assert second.status_code == 200
    assert second.json() == {"status": "processed", "cancelled_count": 0, "return_prompt_created": False}

    # Return visit after another 8 days when Training reports active plan
    def _active_plan_get(url, headers=None, timeout=None):
        assert url == f"http://training.internal/internal/v1/clients/{client_id}/active-plan-summary"
        assert headers == {"X-Service-Key": "test-service-key"}
        return httpx.Response(200, json={"has_current_plan": True, "plan_version_id": str(uuid4())},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr("backend.engagement.ingestion.httpx.get", _active_plan_get)
    third = client.post(
        "/internal/v1/events/visit-confirmed",
        headers={"X-Service-Key": "test-service-key"},
        json={
            "event_id": str(uuid4()),
            "client_id": client_id,
            "visit_id": str(uuid4()),
            "occurred_at": "2026-12-17T18:00:00+07:00",
        },
    )
    assert third.status_code == 200
    assert third.json() == {"status": "processed", "cancelled_count": 0, "return_prompt_created": True}

    # Return visit after another 8 days when Training responds HTTP 500: still succeeds with no prompt
    def _error_status_get(url, headers=None, timeout=None):
        return httpx.Response(500, json={"error": "boom"}, request=httpx.Request("GET", url))

    monkeypatch.setattr("backend.engagement.ingestion.httpx.get", _error_status_get)
    fourth = client.post(
        "/internal/v1/events/visit-confirmed",
        headers={"X-Service-Key": "test-service-key"},
        json={
            "event_id": str(uuid4()),
            "client_id": client_id,
            "visit_id": str(uuid4()),
            "occurred_at": "2026-12-25T11:00:00Z",
        },
    )
    assert fourth.status_code == 200
    assert fourth.json() == {"status": "processed", "cancelled_count": 0, "return_prompt_created": False}


def test_schema_partial_unique_indexes_and_model_defaults(engagement_session):
    client_id = uuid4()
    with engagement_session() as db:
        pref = DeliveryPreference(client_id=client_id)
        db.add(pref)
        db.flush()
        assert pref.inbox_enabled is True
        assert pref.email_enabled is False
        assert pref.email_address is None

        c1 = Campaign(
            id=uuid4(),
            owner_id=uuid4(),
            scope="club",
            name="Campaign A",
            channels=["inbox"],
            subject_template="Subj",
            body_template="Body",
        )
        c2 = Campaign(
            id=uuid4(),
            owner_id=uuid4(),
            scope="club",
            name="Campaign B",
            channels=["email"],
            subject_template="Subj B",
            body_template="Body B",
        )
        db.add_all([c1, c2])
        db.flush()
        assert c1.status == "active"
        assert c1.absence_days_threshold == 14

        # Two campaign messages with different campaign_id and system_kind=None are allowed
        m1 = Message(
            id=uuid4(),
            client_id=client_id,
            campaign_id=c1.id,
            system_kind=None,
            channel="inbox",
            absence_period_key="p1",
            status="queued",
            subject="S1",
            body="B1",
            reason_code="CAMPAIGN_THRESHOLD",
        )
        m2 = Message(
            id=uuid4(),
            client_id=client_id,
            campaign_id=c2.id,
            system_kind=None,
            channel="inbox",
            absence_period_key="p1",
            status="queued",
            subject="S2",
            body="B2",
            reason_code="CAMPAIGN_THRESHOLD",
        )
        # Two system messages with different system_kind and campaign_id=None are allowed
        s1 = Message(
            id=uuid4(),
            client_id=client_id,
            campaign_id=None,
            system_kind="return_plan_review",
            channel="inbox",
            absence_period_key="p1",
            status="sent",
            subject="R1",
            body="RB1",
            reason_code="RETURN_AFTER_BREAK",
        )
        s2 = Message(
            id=uuid4(),
            client_id=client_id,
            campaign_id=None,
            system_kind="other_system_notice",
            channel="inbox",
            absence_period_key="p1",
            status="sent",
            subject="R2",
            body="RB2",
            reason_code="OTHER",
        )
        db.add_all([m1, m2, s1, s2])
        db.flush()

        attempt = DeliveryAttempt(
            id=uuid4(),
            message_id=m1.id,
            channel="email",
            status="uncertain",
            error_message="SMTP disconnect after DATA",
        )
        db.add(attempt)
        db.commit()

    # Duplicate logical campaign message raises IntegrityError
    with engagement_session() as db:
        db.add(
            Message(
                id=uuid4(),
                client_id=client_id,
                campaign_id=c1.id,
                system_kind=None,
                channel="inbox",
                absence_period_key="p1",
                status="queued",
                subject="Dup",
                body="Dup",
                reason_code="CAMPAIGN_THRESHOLD",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    # Duplicate logical system message raises IntegrityError
    with engagement_session() as db:
        db.add(
            Message(
                id=uuid4(),
                client_id=client_id,
                campaign_id=None,
                system_kind="return_plan_review",
                channel="inbox",
                absence_period_key="p1",
                status="sent",
                subject="Dup",
                body="Dup",
                reason_code="RETURN_AFTER_BREAK",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_empty_return_break_days_env_and_duplicate_return_prompt_conflict(engagement_session, monkeypatch):
    monkeypatch.setenv("RETURN_BREAK_DAYS", "")
    client_id = uuid4()
    v1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    v2 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    v2_id = uuid4()
    preexisting_key = make_period_key(v2, v2_id)

    with engagement_session() as db:
        # First visit establishes summary
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=v1),
            has_plan_lookup=lambda _cid: True,
        )
        # Pre-seed a conflicting return_plan_review message for v2's period to exercise on_conflict_do_nothing
        db.add(
            Message(
                id=uuid4(),
                client_id=client_id,
                campaign_id=None,
                system_kind="return_plan_review",
                channel="inbox",
                absence_period_key=preexisting_key,
                status="sent",
                subject="Existing",
                body="Existing",
                reason_code="RETURN_AFTER_BREAK",
            )
        )
        db.commit()

        # Empty RETURN_BREAK_DAYS="" must fall back to 7 (no ValueError) and conflict must be ignored cleanly
        res = ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=v2_id, occurred_at=v2),
            has_plan_lookup=lambda _cid: True,
        )
        assert res.status == "processed"
        assert res.return_prompt_created is False
        msgs = db.scalars(select(Message).where(Message.client_id == client_id)).all()
        assert len(msgs) == 1


def test_alembic_0001_engagement_core_upgrade_and_downgrade(tmp_path, monkeypatch):
    db_file = tmp_path / "alembic_engagement.db"
    monkeypatch.setenv("ENGAGEMENT_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    if engagement_db.engine.cache_info().currsize:
        engagement_db.engine().dispose()
    engagement_db.engine.cache_clear()

    cfg = Config("backend/engagement/alembic.ini")
    try:
        command.upgrade(cfg, "head")
        insp = inspect(engagement_db.engine())
        tables = set(insp.get_table_names())
        assert {
            "processed_events",
            "activity_summaries",
            "delivery_preferences",
            "campaigns",
            "messages",
            "delivery_attempts",
        }.issubset(tables)
        summary_indexes = {idx["name"] for idx in insp.get_indexes("activity_summaries")}
        message_indexes = {idx["name"] for idx in insp.get_indexes("messages")}
        attempt_indexes = {idx["name"] for idx in insp.get_indexes("delivery_attempts")}
        assert "ix_activity_summaries_next_check" in summary_indexes
        assert {"ix_messages_client_id", "uq_messages_campaign_logical", "uq_messages_system_logical"}.issubset(
            message_indexes
        )
        assert "ix_delivery_attempts_message_id" in attempt_indexes

        command.downgrade(cfg, "base")
        insp_after = inspect(engagement_db.engine())
        assert set(insp_after.get_table_names()) == {"alembic_version"}

        command.upgrade(cfg, "head")
        assert "messages" in set(inspect(engagement_db.engine()).get_table_names())
    finally:
        if engagement_db.engine.cache_info().currsize:
            engagement_db.engine().dispose()
        engagement_db.engine.cache_clear()


def test_legacy_campaigns_paused_keep_history(tmp_path, monkeypatch):
    from sqlalchemy import MetaData, Table

    monkeypatch.setenv('ENGAGEMENT_DATABASE_URL', f'sqlite:///{tmp_path / "legacy_campaigns.db"}')
    engagement_db.engine.cache_clear()
    cfg = Config('backend/engagement/alembic.ini')
    try:
        command.upgrade(cfg, '0003')
        engine = engagement_db.engine()
        metadata = MetaData()
        campaigns = Table('campaigns', metadata, autoload_with=engine)
        messages = Table('messages', metadata, autoload_with=engine)
        attempts = Table('delivery_attempts', metadata, autoload_with=engine)
        active, paused, client_id = uuid4(), uuid4(), uuid4()
        by_status = {status: uuid4() for status in ('queued', 'sent', 'uncertain')}
        with engine.begin() as conn:
            for cid, status in ((active, 'active'), (paused, 'paused')):
                conn.execute(campaigns.insert().values(id=cid.hex, name='Legacy', status=status,
                                                      channels=['email'], subject_template='Old', body_template='Old'))
            for status, mid in by_status.items():
                conn.execute(messages.insert().values(id=mid.hex, campaign_id=active.hex, client_id=client_id.hex,
                                                     channel='email', absence_period_key=status, status=status,
                                                     subject='Subject', body='Body', reason_code='OLD'))
            conn.execute(attempts.insert().values(id=uuid4().hex, message_id=by_status['uncertain'].hex,
                                                 channel='email', status='uncertain', error_message='Old error'))
        command.upgrade(cfg, 'head')
        with engagement_db.Session() as db:
            for cid in (active, paused):
                campaign = db.get(Campaign, cid)
                assert campaign.status == 'paused' and campaign.owner_id is None and campaign.scope == 'legacy'
                assert campaign.pause_reason == 'LEGACY_SCOPE_UNASSIGNED'
            assert {row.status: row.id for row in db.scalars(select(Message))} == by_status
            attempt = db.scalar(select(DeliveryAttempt))
            assert attempt.message_id == by_status['uncertain'] and attempt.error_message == 'Old error'
    finally:
        engagement_db.engine().dispose()
        engagement_db.engine.cache_clear()
