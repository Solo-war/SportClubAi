from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import smtplib
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

from backend.engagement import db as engagement_db
from backend.tests.campaign_helpers import CLUB_OWNER, install_club_scope
from backend.engagement.campaigns import deliver_message_now, queue_due_campaign_messages
from backend.engagement.clock import ensure_utc, make_period_key, next_midnight_utc
from backend.engagement.ingestion import VisitConfirmedEvent, ingest_visit_confirmed
from backend.engagement.mailer import UncertainDeliveryError, send_smtp_email
from backend.engagement.models import ActivitySummary, Campaign, DeliveryAttempt, DeliveryPreference, Message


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
    clients = install_club_scope(monkeypatch)
    factory = engagement_db.sessionmaker(engine, expire_on_commit=False, info={"active_clients": clients})
    try:
        yield factory
    finally:
        engine.dispose()


def _seed_queued_messages(db, *, client_id=None, channels=None, email="demo@example.test"):
    cid = client_id or uuid4()
    db.info["active_clients"].add(cid)
    v1 = uuid4()
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    day_14 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)

    campaign = Campaign(
        id=uuid4(),
        owner_id=CLUB_OWNER,
        scope="club",
        name="14d retention",
        status="active",
        absence_days_threshold=14,
        channels=channels or ["inbox", "email"],
        subject_template="С возвращением в зал",
        body_template="Ваша программа ждёт вас.",
        action_path="/app/plans/current",
    )
    db.add(campaign)
    db.add(
        ActivitySummary(
            client_id=cid,
            last_visit_id=v1,
            last_visited_at=t1,
            absence_period_key=make_period_key(t1, v1),
            risk_score=0.60,
            next_check_at=next_midnight_utc(1, t1),
        )
    )
    db.add(
        DeliveryPreference(
            client_id=cid,
            inbox_enabled=True,
            email_enabled=email is not None,
            email_address=email,
        )
    )
    db.commit()

    ids = queue_due_campaign_messages(db, now=day_14)
    msgs = db.scalars(
        select(Message)
        .where(Message.id.in_(ids), Message.campaign_id == campaign.id)
        .order_by(Message.channel)
    ).all()
    return cid, campaign, {m.channel: m for m in msgs}


def test_worker_cancels_when_fresh_visit_or_pause_happened_before_send(engagement_session):
    sent_calls: list[tuple[str, str, str]] = []

    def _recording_send(to_addr: str, subject: str, body: str) -> None:
        sent_calls.append((to_addr, subject, body))

    # Case 1: Fresh visit changes absence_period_key (race where queued message still existed before worker check)
    with engagement_session() as db:
        cid1, _camp1, by_channel1 = _seed_queued_messages(db, channels=["email"])
        email_msg1 = by_channel1["email"]
        summary1 = db.get(ActivitySummary, cid1)
        newer_visit = uuid4()
        newer_ts = datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc)
        summary1.last_visit_id = newer_visit
        summary1.last_visited_at = newer_ts
        summary1.absence_period_key = make_period_key(newer_ts, newer_visit)
        db.commit()

        status1 = deliver_message_now(db, email_msg1.id, send_email=_recording_send)
        assert status1 == "cancelled"
        db.refresh(email_msg1)
        assert email_msg1.status == "cancelled"
        assert email_msg1.cancel_reason == "RETURN_VISIT_CONFIRMED"
        assert sent_calls == []

    # Case 1b: Full ingest_visit_confirmed already cancelled queued message before worker runs
    with engagement_session() as db:
        cid1b, _camp1b, by_channel1b = _seed_queued_messages(db, channels=["email"])
        email_msg1b = by_channel1b["email"]
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(
                event_id=uuid4(),
                client_id=cid1b,
                visit_id=uuid4(),
                occurred_at=datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc),
            ),
            has_plan_lookup=lambda _cid: False,
        )
        assert deliver_message_now(db, email_msg1b.id, send_email=_recording_send) == "cancelled"
        db.refresh(email_msg1b)
        assert email_msg1b.status == "cancelled"
        assert email_msg1b.cancel_reason == "RETURN_VISIT_CONFIRMED"
        assert sent_calls == []

    # Case 2: Campaign paused before worker runs
    with engagement_session() as db:
        _cid2, camp2, by_channel2 = _seed_queued_messages(db, channels=["email"])
        email_msg2 = by_channel2["email"]
        camp2.status = "paused"
        db.commit()

        status2 = deliver_message_now(db, email_msg2.id, send_email=_recording_send)
        assert status2 == "cancelled"
        db.refresh(email_msg2)
        assert email_msg2.status == "cancelled"
        assert email_msg2.cancel_reason == "CAMPAIGN_PAUSED"
        assert sent_calls == []

    # Case 3: Client disabled channel or cleared email before worker runs
    with engagement_session() as db:
        cid3, _camp3, by_channel3 = _seed_queued_messages(db, channels=["inbox", "email"])
        inbox_msg3 = by_channel3["inbox"]
        email_msg3 = by_channel3["email"]
        pref3 = db.get(DeliveryPreference, cid3)
        pref3.email_enabled = False
        pref3.inbox_enabled = False
        db.commit()

        assert deliver_message_now(db, email_msg3.id, send_email=_recording_send) == "cancelled"
        assert deliver_message_now(db, inbox_msg3.id, send_email=_recording_send) == "cancelled"
        db.refresh(email_msg3)
        db.refresh(inbox_msg3)
        assert email_msg3.status == "cancelled"
        assert email_msg3.cancel_reason == "CHANNEL_DISABLED"
        assert inbox_msg3.status == "cancelled"
        assert inbox_msg3.cancel_reason == "CHANNEL_DISABLED"
        assert sent_calls == []

    # Case 3b: Client left email_enabled=True but cleared email_address to None
    with engagement_session() as db:
        cid3b, _camp3b, by_channel3b = _seed_queued_messages(db, channels=["email"])
        email_msg3b = by_channel3b["email"]
        pref3b = db.get(DeliveryPreference, cid3b)
        pref3b.email_address = None
        db.commit()

        assert deliver_message_now(db, email_msg3b.id, send_email=_recording_send) == "cancelled"
        db.refresh(email_msg3b)
        assert email_msg3b.status == "cancelled"
        assert email_msg3b.cancel_reason == "CHANNEL_DISABLED"
        assert sent_calls == []


def test_smtp_uncertain_disconnect_records_uncertain_status(engagement_session, monkeypatch):
    # Direct mailer unit check: SMTPServerDisconnected and TimeoutError -> UncertainDeliveryError
    class _FakeSMTP:
        def __init__(self, host, port, timeout=None):
            self.host = host
            self.port = port
            self.timeout = timeout
            self.closed = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.closed = True

        def close(self):
            self.closed = True

        def send_message(self, msg):
            assert isinstance(msg, EmailMessage)
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed after DATA")

    monkeypatch.setenv("SMTP_HOST", "mailpit")
    monkeypatch.setenv("SMTP_PORT", "1025")
    monkeypatch.setattr("backend.engagement.mailer.smtplib.SMTP", _FakeSMTP)

    with pytest.raises(UncertainDeliveryError):
        send_smtp_email("demo@example.test", "Subj", "Body")

    # TimeoutError during send_message also becomes UncertainDeliveryError
    class _TimeoutSMTP(_FakeSMTP):
        def send_message(self, msg):
            raise TimeoutError("timed out waiting for 250 OK")

    monkeypatch.setattr("backend.engagement.mailer.smtplib.SMTP", _TimeoutSMTP)
    with pytest.raises(UncertainDeliveryError):
        send_smtp_email("demo@example.test", "Subj", "Body")

    # Direct mailer happy path: verifies host, port, timeout=5, headers, and body
    captured: list[tuple[str, int, float | None, EmailMessage]] = []

    class _SuccessSMTP(_FakeSMTP):
        def send_message(self, msg):
            captured.append((self.host, self.port, self.timeout, msg))

    monkeypatch.setattr("backend.engagement.mailer.smtplib.SMTP", _SuccessSMTP)
    send_smtp_email("demo@example.test", "Тема письма", "Текст письма")
    assert len(captured) == 1
    assert captured[0][:3] == ("mailpit", 1025, 5)
    assert captured[0][3]["To"] == "demo@example.test"
    assert captured[0][3]["Subject"] == "Тема письма"
    assert "Текст письма" in captured[0][3].get_content()

    # Connection error before send_message stays OSError -> failed (not uncertain)
    class _ConnectFailSMTP:
        def __init__(self, host, port, timeout=None):
            raise ConnectionRefusedError("Mailpit unreachable")

    monkeypatch.setattr("backend.engagement.mailer.smtplib.SMTP", _ConnectFailSMTP)
    with pytest.raises(ConnectionRefusedError):
        send_smtp_email("demo@example.test", "Subj", "Body")

    # Worker saves DeliveryAttempt(status="uncertain") and Message(status="uncertain")
    with engagement_session() as db:
        _cid, _camp, by_channel = _seed_queued_messages(db, channels=["email"])
        email_msg = by_channel["email"]

        def _uncertain_send(_to: str, _subj: str, _body: str) -> None:
            raise UncertainDeliveryError("SMTPServerDisconnected after DATA")

        status = deliver_message_now(db, email_msg.id, send_email=_uncertain_send)
        assert status == "uncertain"
        db.refresh(email_msg)
        assert email_msg.status == "uncertain"
        assert email_msg.sent_at is None
        attempts = db.scalars(select(DeliveryAttempt).where(DeliveryAttempt.message_id == email_msg.id)).all()
        assert len(attempts) == 1
        assert attempts[0].status == "uncertain"
        assert attempts[0].channel == "email"
        assert "SMTPServerDisconnected" in (attempts[0].error_message or "")

    # Non-uncertain SMTPException becomes failed
    with engagement_session() as db:
        _cid, _camp, by_channel = _seed_queued_messages(db, channels=["email"])
        email_msg = by_channel["email"]

        def _refused_send(_to: str, _subj: str, _body: str) -> None:
            raise smtplib.SMTPRecipientsRefused({"demo@example.test": (550, b"No such user")})

        status = deliver_message_now(db, email_msg.id, send_email=_refused_send)
        assert status == "failed"
        db.refresh(email_msg)
        assert email_msg.status == "failed"
        assert email_msg.sent_at is None
        attempts = db.scalars(select(DeliveryAttempt).where(DeliveryAttempt.message_id == email_msg.id)).all()
        assert len(attempts) == 1
        assert attempts[0].status == "failed"


def test_inbox_and_email_success_mark_sent_with_attempt(engagement_session, monkeypatch):
    from backend.engagement import tasks as tasks_mod

    deliveries: list[tuple[str, str, str]] = []
    sent_now = datetime(2026, 12, 15, 10, 5, tzinfo=timezone.utc)

    def _ok_send(to_addr: str, subject: str, body: str) -> None:
        deliveries.append((to_addr, subject, body))

    with engagement_session() as db:
        _cid, _camp, by_channel = _seed_queued_messages(db, channels=["inbox", "email"], email="demo@example.test")
        inbox_msg = by_channel["inbox"]
        email_msg = by_channel["email"]

        assert deliver_message_now(db, inbox_msg.id, send_email=_ok_send, now=sent_now) == "sent"
        assert deliver_message_now(db, email_msg.id, send_email=_ok_send, now=sent_now) == "sent"
        # Re-delivery on already-sent message is a no-op
        assert deliver_message_now(db, email_msg.id, send_email=_ok_send, now=sent_now) == "sent"

        db.refresh(inbox_msg)
        db.refresh(email_msg)
        assert inbox_msg.status == "sent"
        assert ensure_utc(inbox_msg.sent_at) == sent_now
        assert db.scalars(select(DeliveryAttempt).where(DeliveryAttempt.message_id == inbox_msg.id)).all() == []

        assert email_msg.status == "sent"
        assert ensure_utc(email_msg.sent_at) == sent_now
        assert deliveries == [("demo@example.test", "С возвращением в зал", "Ваша программа ждёт вас.")]

        attempts = db.scalars(select(DeliveryAttempt).where(DeliveryAttempt.message_id == email_msg.id)).all()
        assert len(attempts) == 1
        assert attempts[0].status == "succeeded"
        assert attempts[0].channel == "email"
        assert attempts[0].error_message is None

    # Also verify Celery task wrapper `deliver_message` delegates cleanly via session_factory
    with engagement_session() as db:
        _cid2, _camp2, by_channel2 = _seed_queued_messages(db, channels=["inbox"])
        inbox_id2 = by_channel2["inbox"].id

    monkeypatch.setattr(tasks_mod, "session_factory", lambda: engagement_session)
    assert tasks_mod.deliver_message(str(inbox_id2), now_iso=sent_now.isoformat()) == "sent"


def test_deliver_message_now_default_mailer_fallback_invokes_smtp(engagement_session, monkeypatch):
    sent_now = datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc)
    captured = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=5):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def send_message(self, msg):
            captured.append((self.host, self.port, msg["To"], msg["Subject"]))

    monkeypatch.setenv("SMTP_HOST", "mailpit-test")
    monkeypatch.setenv("SMTP_PORT", "1025")
    monkeypatch.setattr("backend.engagement.mailer.smtplib.SMTP", FakeSMTP)

    with engagement_session() as db:
        _cid, _camp, by_channel = _seed_queued_messages(db, channels=["email"])
        email_msg = by_channel["email"]
        # Call deliver_message_now WITHOUT send_email to exercise default send_smtp_email wiring
        assert deliver_message_now(db, email_msg.id, now=sent_now) == "sent"
        db.refresh(email_msg)
        assert email_msg.status == "sent"
        assert captured == [("mailpit-test", 1025, "demo@example.test", "С возвращением в зал")]


def test_scope_revoked_before_delivery(engagement_session):
    sent = []
    with engagement_session() as db:
        cid, campaign, messages = _seed_queued_messages(db, channels=['email'])
        db.info['active_clients'].remove(cid)
        mid = messages['email'].id
        assert deliver_message_now(db, mid, send_email=lambda *args: sent.append(args)) == 'cancelled'
        assert db.get(Message, mid).cancel_reason == 'SCOPE_REVOKED'
        assert sent == []


def test_scope_fetch_unavailable_retries(engagement_session, monkeypatch):
    import httpx
    sent = []
    with engagement_session() as db:
        _cid, _campaign, messages = _seed_queued_messages(db, channels=['email'])
        mid = messages['email'].id
        def unavailable(*args, **kwargs):
            raise httpx.ConnectError('Clients unavailable')
        with monkeypatch.context() as blocked:
            blocked.setattr('backend.auth_client.httpx.post', unavailable)
            assert deliver_message_now(db, mid, send_email=lambda *args: sent.append(args)) == 'queued'
            assert db.get(Message, mid).status == 'queued'
            assert sent == []
        assert deliver_message_now(db, mid, send_email=lambda *args: sent.append(args)) == 'sent'
        assert len(sent) == 1


def test_queued_legacy_campaign_stays_unsent(engagement_session):
    sent = []
    with engagement_session() as db:
        _cid, campaign, messages = _seed_queued_messages(db, channels=['email'])
        campaign.scope = 'legacy'
        campaign.owner_id = None
        campaign.status = 'paused'
        campaign.pause_reason = 'LEGACY_SCOPE_UNASSIGNED'
        db.commit()
        mid = messages['email'].id
        assert deliver_message_now(db, mid, send_email=lambda *args: sent.append(args)) == 'cancelled'
        assert sent == []
