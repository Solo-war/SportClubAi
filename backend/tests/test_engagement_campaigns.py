from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

from backend.engagement import db as engagement_db
from backend.tests.campaign_helpers import CLUB_OWNER, install_club_scope
from backend.engagement.campaigns import (
    is_early_owl_signal,
    preview_campaign_audience,
    queue_due_campaign_messages,
)
from backend.engagement.clock import ensure_utc, make_period_key, next_midnight_utc
from backend.engagement.models import ActivitySummary, Campaign, DeliveryPreference, Message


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


def _add_summary(
    db,
    *,
    client_id=None,
    last_visited_at: datetime,
    risk_score: float | None = None,
    next_check_at: datetime | None = None,
) -> ActivitySummary:
    cid = client_id or uuid4()
    db.info["active_clients"].add(cid)
    vid = uuid4()
    last_utc = ensure_utc(last_visited_at)
    summary = ActivitySummary(
        client_id=cid,
        last_visit_id=vid,
        last_visited_at=last_utc,
        absence_period_key=make_period_key(last_utc, vid),
        risk_score=risk_score,
        next_check_at=ensure_utc(next_check_at) if next_check_at else next_midnight_utc(1, last_utc),
    )
    db.add(summary)
    return summary


def _add_campaign(
    db,
    *,
    name: str = "14 дней без визита",
    status: str = "active",
    threshold: int = 14,
    channels: list[str] | None = None,
) -> Campaign:
    campaign = Campaign(
        id=uuid4(),
        owner_id=CLUB_OWNER,
        scope="club",
        name=name,
        status=status,
        absence_days_threshold=threshold,
        channels=channels if channels is not None else ["inbox", "email"],
        subject_template="Давно не виделись",
        body_template="Запланируйте следующую тренировку.",
        action_path="/app/plans/current",
    )
    db.add(campaign)
    return campaign


def test_early_owl_signal_does_not_trigger_14_day_campaign(engagement_session):
    assert is_early_owl_signal(6, 0.50) is False
    assert is_early_owl_signal(7, 0.49) is False
    assert is_early_owl_signal(7, None) is False
    assert is_early_owl_signal(7, 0.50) is True

    last_visit = datetime(2026, 12, 1, 18, 0, tzinfo=timezone(timedelta(hours=7)))
    day_7_now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone(timedelta(hours=7)))
    day_6_now = datetime(2026, 12, 7, 23, 59, tzinfo=timezone(timedelta(hours=7)))

    c_early = uuid4()
    c_below_days = uuid4()
    c_below_risk = uuid4()
    c_unassigned = uuid4()

    with engagement_session() as db:
        campaign = _add_campaign(db, threshold=14, channels=["inbox", "email"])
        _add_summary(db, client_id=c_early, last_visited_at=last_visit, risk_score=0.50)
        _add_summary(db, client_id=c_below_days, last_visited_at=last_visit + timedelta(days=1), risk_score=0.80)
        _add_summary(db, client_id=c_below_risk, last_visited_at=last_visit, risk_score=0.49)
        _add_summary(db, client_id=c_unassigned, last_visited_at=last_visit, risk_score=0.90)
        db.commit()

        preview = preview_campaign_audience(
            db,
            campaign,
            allowed_client_ids={c_early, c_below_days, c_below_risk},
            now=day_7_now,
        )
        assert {item.client_id for item in preview} == {c_early, c_below_days, c_below_risk}
        by_id = {item.client_id: item for item in preview}

        assert by_id[c_early].days_absent == 7
        assert by_id[c_early].early_signal is True
        assert by_id[c_early].eligible is False
        assert by_id[c_early].reason_codes == ["BELOW_THRESHOLD", "EARLY_OWL_SIGNAL"]

        assert by_id[c_below_days].days_absent == 6
        assert by_id[c_below_days].early_signal is False
        assert by_id[c_below_days].eligible is False
        assert by_id[c_below_days].reason_codes == ["BELOW_THRESHOLD"]

        assert by_id[c_below_risk].days_absent == 7
        assert by_id[c_below_risk].early_signal is False
        assert by_id[c_below_risk].eligible is False

        assert preview_campaign_audience(db, campaign, allowed_client_ids=set(), now=day_7_now) == []

        queued_day_6 = queue_due_campaign_messages(db, now=day_6_now)
        queued_day_7 = queue_due_campaign_messages(db, now=day_7_now)
        assert queued_day_6 == []
        assert queued_day_7 == []
        assert db.scalars(select(Message)).all() == []


def test_14_day_campaign_creates_unique_logical_message_and_ignores_repeats(engagement_session):
    last_visit = datetime(2026, 12, 1, 18, 0, tzinfo=timezone(timedelta(hours=7)))
    exact_day_14 = datetime(2026, 12, 15, 0, 0, tzinfo=timezone(timedelta(hours=7)))
    client_id = uuid4()

    with engagement_session() as db:
        campaign = _add_campaign(db, threshold=14, channels=["inbox", "email"])
        summary = _add_summary(db, client_id=client_id, last_visited_at=last_visit, risk_score=0.60)
        db.add(
            DeliveryPreference(
                client_id=client_id,
                inbox_enabled=True,
                email_enabled=True,
                email_address="demo@example.test",
            )
        )
        db.commit()

        before = preview_campaign_audience(db, campaign, now=exact_day_14)
        assert len(before) == 1
        assert before[0].eligible is True
        assert before[0].early_signal is True
        assert before[0].days_absent == 14
        assert before[0].reason_codes == ["ABSENCE_THRESHOLD_REACHED", "EARLY_OWL_SIGNAL"]

        created_first = queue_due_campaign_messages(db, now=exact_day_14)
        assert len(created_first) == 2

        msgs = db.scalars(select(Message).order_by(Message.channel)).all()
        assert [m.channel for m in msgs] == ["email", "inbox"]
        assert all(m.status == "queued" for m in msgs)
        assert all(m.campaign_id == campaign.id for m in msgs)
        assert all(m.reason_code == "ABSENCE_THRESHOLD_REACHED" for m in msgs)
        assert all(m.action_path == "/app/plans/current" for m in msgs)

        after = preview_campaign_audience(db, campaign, now=exact_day_14)
        assert after[0].eligible is False
        assert "ALREADY_NOTIFIED" in after[0].reason_codes

        # Force next_check_at back into due range to verify logical uniqueness on repeat scan.
        summary.next_check_at = exact_day_14 - timedelta(minutes=5)
        db.commit()

        created_second = queue_due_campaign_messages(db, now=exact_day_14)
        assert created_second == []
        assert len(db.scalars(select(Message)).all()) == 2


def test_paused_campaign_and_disabled_channel_queue_nothing(engagement_session):
    last_visit = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    day_15 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)

    c_default = uuid4()
    c_no_email_addr = uuid4()
    c_all_disabled = uuid4()

    with engagement_session() as db:
        _add_campaign(db, name="Paused", status="paused", threshold=14, channels=["inbox", "email"])
        email_only = _add_campaign(db, name="Email only", status="active", threshold=14, channels=["email"])
        both = _add_campaign(db, name="Both", status="active", threshold=14, channels=["inbox", "email"])

        _add_summary(db, client_id=c_default, last_visited_at=last_visit)
        _add_summary(db, client_id=c_no_email_addr, last_visited_at=last_visit)
        _add_summary(db, client_id=c_all_disabled, last_visited_at=last_visit)

        # c_default has no DeliveryPreference row -> defaults to inbox=True, email=False
        db.add(
            DeliveryPreference(
                client_id=c_no_email_addr,
                inbox_enabled=True,
                email_enabled=True,
                email_address=None,
            )
        )
        db.add(
            DeliveryPreference(
                client_id=c_all_disabled,
                inbox_enabled=False,
                email_enabled=False,
                email_address=None,
            )
        )
        db.commit()

        preview_all_disabled = preview_campaign_audience(
            db,
            both,
            allowed_client_ids={c_all_disabled},
            now=day_15,
        )
        assert len(preview_all_disabled) == 1
        assert preview_all_disabled[0].eligible is False
        assert preview_all_disabled[0].reason_codes == ["ABSENCE_THRESHOLD_REACHED", "NO_ENABLED_CHANNELS"]

        created_ids = queue_due_campaign_messages(db, now=day_15)
        msgs = db.scalars(select(Message).where(Message.id.in_(created_ids))).all()
        assert len(msgs) == 2
        assert {(m.client_id, m.campaign_id, m.channel) for m in msgs} == {
            (c_default, both.id, "inbox"),
            (c_no_email_addr, both.id, "inbox"),
        }
        assert all(m.campaign_id != email_only.id for m in msgs)


def test_only_due_next_check_at_summaries_are_scanned(engagement_session):
    last_visit = datetime(2026, 12, 1, 18, 0, tzinfo=timezone(timedelta(hours=7)))
    day_2 = datetime(2026, 12, 3, 12, 0, tzinfo=timezone(timedelta(hours=7)))
    day_10 = datetime(2026, 12, 11, 12, 0, tzinfo=timezone(timedelta(hours=7)))
    day_14 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone(timedelta(hours=7)))

    c_due = uuid4()
    c_deferred = uuid4()

    with engagement_session() as db:
        camp_10 = _add_campaign(db, name="10d", threshold=10, channels=["inbox"])
        camp_14 = _add_campaign(db, name="14d", threshold=14, channels=["inbox"])

        s_due = _add_summary(db, client_id=c_due, last_visited_at=last_visit)
        # Artificially already past 14 days, but next_check_at is in the future so Beat skips it.
        s_deferred = _add_summary(
            db,
            client_id=c_deferred,
            last_visited_at=last_visit - timedelta(days=20),
            next_check_at=day_14,
        )
        db.commit()

        # On day 2: s_due is checked, 0 messages queued, next_check_at jumps to 10-day midnight.
        assert queue_due_campaign_messages(db, now=day_2) == []
        db.refresh(s_due)
        db.refresh(s_deferred)
        assert ensure_utc(s_due.next_check_at) == next_midnight_utc(10, last_visit)
        assert ensure_utc(s_deferred.next_check_at) == ensure_utc(day_14)

        # On day 10: camp_10 fires for s_due; next_check_at advances to 14-day midnight; s_deferred still skipped.
        day_10_ids = queue_due_campaign_messages(db, now=day_10)
        assert len(day_10_ids) == 1
        assert db.get(Message, day_10_ids[0]).campaign_id == camp_10.id
        db.refresh(s_due)
        assert ensure_utc(s_due.next_check_at) == next_midnight_utc(14, last_visit)

        # On day 14: both s_due (camp_14) and s_deferred (camp_10 & camp_14) fire; next_check_at moves to +1 day.
        day_14_ids = queue_due_campaign_messages(db, now=day_14)
        assert len(day_14_ids) == 3
        db.refresh(s_due)
        db.refresh(s_deferred)
        assert ensure_utc(s_due.next_check_at) == next_midnight_utc(1, day_14)
        assert ensure_utc(s_deferred.next_check_at) == next_midnight_utc(1, day_14)
        assert camp_14.id in {db.get(Message, mid).campaign_id for mid in day_14_ids}

        # When no active campaigns exist, due summary still advances to next_midnight_utc(1, now).
        camp_10.status = "paused"
        camp_14.status = "paused"
        day_15 = day_14 + timedelta(days=1)
        assert queue_due_campaign_messages(db, now=day_15) == []
        db.refresh(s_due)
        assert ensure_utc(s_due.next_check_at) == next_midnight_utc(1, day_15)


def test_celery_app_config_and_dispatch_due_campaigns_enqueues_delivery(engagement_session, monkeypatch):
    from backend.engagement import celery_app as celery_mod
    from backend.engagement import tasks as tasks_mod

    assert celery_mod.celery_app.conf.task_serializer == "json"
    assert celery_mod.celery_app.conf.result_serializer == "json"
    assert "dispatch-due-campaigns" in celery_mod.celery_app.conf.beat_schedule
    entry = celery_mod.celery_app.conf.beat_schedule["dispatch-due-campaigns"]
    assert entry["task"] == "engagement.dispatch_due_campaigns"

    last_visit = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    day_14 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    with engagement_session() as db:
        _add_campaign(db, threshold=14, channels=["inbox"])
        _add_summary(db, client_id=uuid4(), last_visited_at=last_visit)
        db.commit()

    enqueued: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(tasks_mod, "session_factory", lambda: engagement_session)
    monkeypatch.setattr(
        tasks_mod.deliver_message,
        "delay",
        lambda *args, **kwargs: enqueued.append((args, kwargs)),
    )

    queued_ids = tasks_mod.dispatch_due_campaigns(now_iso=day_14.isoformat())
    assert len(queued_ids) == 1
    assert len(enqueued) == 1
    assert enqueued[0][0] == (queued_ids[0],)

    # Repeat dispatch creates no duplicate message, but retries the committed queued delivery.
    assert tasks_mod.dispatch_due_campaigns(now_iso=day_14.isoformat()) == []
    assert len(enqueued) == 2
    assert enqueued[1] == enqueued[0]


def test_broker_failure_preserves_queued_delivery(engagement_session, monkeypatch):
    from backend.engagement import tasks as tasks_mod
    last_visit = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    now = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    with engagement_session.begin() as db:
        _add_campaign(db, threshold=14, channels=['inbox'])
        _add_summary(db, last_visited_at=last_visit)
    monkeypatch.setattr(tasks_mod, 'session_factory', lambda: engagement_session)
    def failure(*args, **kwargs):
        raise OSError('broker unavailable')
    monkeypatch.setattr(tasks_mod.deliver_message, 'delay', failure)
    with pytest.raises(OSError):
        tasks_mod.dispatch_due_campaigns(now_iso=now.isoformat())
    with engagement_session() as db:
        queued = db.scalars(select(Message)).all()
        assert len(queued) == 1 and queued[0].status == 'queued'
        original = queued[0].id
    enqueued = []
    monkeypatch.setattr(tasks_mod.deliver_message, 'delay', lambda mid, **kwargs: enqueued.append(mid))
    tasks_mod.dispatch_due_campaigns(now_iso=now.isoformat())
    assert enqueued == [str(original)]
    with engagement_session() as db:
        assert len(db.scalars(select(Message)).all()) == 1


def test_scope_fetch_unavailable_keeps_due_schedule(engagement_session, monkeypatch):
    import httpx
    now = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    with engagement_session() as db:
        _add_campaign(db, threshold=14, channels=['inbox'])
        summary = _add_summary(db, last_visited_at=now-timedelta(days=15), next_check_at=now)
        db.commit()
        with monkeypatch.context() as blocked:
            def unavailable(*args, **kwargs):
                raise httpx.ConnectError('Clients unavailable')
            blocked.setattr('backend.auth_client.httpx.post', unavailable)
            assert queue_due_campaign_messages(db, now=now) == []
            db.refresh(summary)
            assert ensure_utc(summary.next_check_at) == now
            assert db.scalars(select(Message)).all() == []
        assert len(queue_due_campaign_messages(db, now=now)) == 1


def test_deliver_email_marks_invalid_header_value_error_as_failed(engagement_session, monkeypatch):
    from backend.engagement.campaigns import deliver_message_now
    from backend.engagement.mailer import send_smtp_email
    from backend.engagement.models import DeliveryAttempt

    owner_id, client_id = uuid4(), uuid4()
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        "backend.engagement.campaigns.campaign_membership",
        lambda campaigns: {c.id: {client_id} for c in campaigns},
    )
    with engagement_session.begin() as db:
        campaign = Campaign(
            name="Legacy newline subject",
            owner_id=owner_id,
            scope="assigned",
            status="active",
            absence_days_threshold=14,
            channels=["email"],
            subject_template="Тема\nс переносом",
            body_template="Текст",
        )
        db.add(campaign)
        db.flush()
        db.add(DeliveryPreference(
            client_id=client_id, inbox_enabled=False, email_enabled=True, email_address="user@example.test",
        ))
        db.add(ActivitySummary(
            client_id=client_id,
            last_visit_id=uuid4(),
            last_visited_at=now - timedelta(days=15),
            next_check_at=now,
            absence_period_key="p-crlf",
        ))
        msg = Message(
            campaign_id=campaign.id,
            client_id=client_id,
            channel="email",
            absence_period_key="p-crlf",
            status="queued",
            subject="Тема\nс переносом",
            body="Текст",
            reason_code="ABSENCE_THRESHOLD_REACHED",
        )
        db.add(msg)
        db.flush()
        msg_id = msg.id
    with engagement_session() as db:
        outcome = deliver_message_now(db, msg_id, now=now, send_email=send_smtp_email)
        assert outcome == "failed"
        saved = db.get(Message, msg_id)
        assert saved.status == "failed"
        attempts = db.scalars(select(DeliveryAttempt).where(DeliveryAttempt.message_id == msg_id)).all()
        assert len(attempts) == 1 and attempts[0].status == "failed"
