from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

from backend.common import ApiError
from backend.engagement import db as engagement_db
from backend.engagement.campaigns import effective_attendance_status, queue_due_campaign_messages
from backend.engagement.clock import ensure_utc
from backend.engagement.ingestion import VisitConfirmedEvent, ingest_visit_confirmed
from backend.engagement.models import ActivitySummary, RiskUpdate
from backend.engagement.risk import (
    MANUAL_PRIOR_VERSION,
    RISK_EVIDENCE_PRESETS,
    RISK_MODEL_VERSION,
    apply_bayesian_risk_update,
    bayesian_update,
    set_client_risk_prior,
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


def test_bayesian_update_matches_report_v22_examples():
    assert RISK_MODEL_VERSION == "bayes_v1_reference"
    assert MANUAL_PRIOR_VERSION == "manual_prior_v1"
    assert RISK_EVIDENCE_PRESETS["return_visit_confirmed"]["p_e_given_h"] == pytest.approx(0.15)
    assert RISK_EVIDENCE_PRESETS["return_visit_confirmed"]["p_e_given_not_h"] == pytest.approx(0.70)
    assert RISK_EVIDENCE_PRESETS["contraindication_complaint"]["p_e_given_h"] == pytest.approx(0.65)
    assert RISK_EVIDENCE_PRESETS["contraindication_complaint"]["p_e_given_not_h"] == pytest.approx(0.20)

    # Report v2.2 § 7.3.2: Sidorov (0.85 -> 0.5484) and Petrov (0.58 -> 0.8178)
    assert bayesian_update(0.85, 0.15, 0.70) == pytest.approx(0.5484, abs=1e-4)
    assert bayesian_update(0.58, 0.65, 0.20) == pytest.approx(0.8178, abs=1e-4)

    for bad_args in [
        (0.0, 0.15, 0.70),
        (1.0, 0.15, 0.70),
        (-0.1, 0.15, 0.70),
        (1.1, 0.15, 0.70),
        (0.5, -0.01, 0.50),
        (0.5, 1.01, 0.50),
        (0.5, 0.50, -0.01),
        (0.5, 0.50, 1.01),
        (0.5, 0.0, 0.0),
        (float("nan"), 0.5, 0.5),
        (True, 0.5, 0.5),
    ]:
        with pytest.raises(ValueError):
            bayesian_update(*bad_args)


def test_duplicate_bayesian_signal_raises_409_and_never_mutates_status(engagement_session):
    client_id = uuid4()
    staff_id = uuid4()
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t_return = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)

    with engagement_session() as db:
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t1),
            has_plan_lookup=lambda _cid: False,
        )
        # Transition to ReturningClient (active with previous_status="sleeping" and returning_since=t_return)
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t_return),
            has_plan_lookup=lambda _cid: False,
        )

        prior_res = set_client_risk_prior(
            db,
            client_id=client_id,
            staff_id=staff_id,
            prior=0.85,
            risk_source="manual_staff",
            now=t_return + timedelta(minutes=5),
        )
        assert prior_res.risk_score == pytest.approx(0.85)
        assert prior_res.risk_model_version == MANUAL_PRIOR_VERSION
        assert prior_res.current_status == "active"
        assert prior_res.previous_status == "sleeping"
        assert ensure_utc(prior_res.returning_since) == t_return

        # First return_visit_confirmed update -> 0.5484, status untouched
        update_res = apply_bayesian_risk_update(
            db,
            client_id=client_id,
            staff_id=staff_id,
            preset="return_visit_confirmed",
            now=t_return + timedelta(minutes=10),
        )
        assert update_res.posterior_score == pytest.approx(0.5484, abs=1e-3)
        assert update_res.risk_score == pytest.approx(0.5484, abs=1e-3)
        assert update_res.risk_model_version == RISK_MODEL_VERSION
        assert update_res.current_status == "active"
        assert update_res.previous_status == "sleeping"
        assert ensure_utc(update_res.returning_since) == t_return

        # Duplicate return_visit_confirmed in same absence_period_key raises 409 DUPLICATE_RISK_SIGNAL
        with pytest.raises(ApiError) as dup_exc:
            apply_bayesian_risk_update(
                db,
                client_id=client_id,
                staff_id=staff_id,
                preset="return_visit_confirmed",
                now=t_return + timedelta(minutes=15),
            )
        assert dup_exc.value.status == 409
        assert dup_exc.value.payload["error"]["code"] == "DUPLICATE_RISK_SIGNAL"

        summary = db.get(ActivitySummary, client_id)
        assert summary is not None
        assert summary.risk_score == pytest.approx(0.5484, abs=1e-3)
        assert summary.current_status == "active"
        assert summary.previous_status == "sleeping"
        assert ensure_utc(summary.returning_since) == t_return

        updates = db.scalars(select(RiskUpdate).where(RiskUpdate.client_id == client_id)).all()
        assert len(updates) == 2

        # A new confirmed visit creates a new absence_period_key, allowing a fresh return_visit_confirmed update
        t_next_visit = t_return + timedelta(days=2)
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t_next_visit),
            has_plan_lookup=lambda _cid: False,
        )
        next_period_res = apply_bayesian_risk_update(
            db,
            client_id=client_id,
            staff_id=staff_id,
            preset="return_visit_confirmed",
            now=t_next_visit + timedelta(minutes=5),
        )
        assert next_period_res.posterior_score == pytest.approx(
            bayesian_update(update_res.posterior_score, 0.15, 0.70), abs=1e-6
        )
        assert next_period_res.current_status == "active"
        assert next_period_res.previous_status == "active"
        assert next_period_res.returning_since is None

        # set_client_risk_prior rejects invalid priors and blank/overlong risk_source with 422
        for bad_prior, bad_source in [
            (-0.01, "manual"),
            (1.01, "manual"),
            (True, "manual"),
            (0.5, "   "),
            (0.5, "x" * 41),
        ]:
            with pytest.raises(ApiError) as prior_err:
                set_client_risk_prior(
                    db,
                    client_id=client_id,
                    staff_id=staff_id,
                    prior=bad_prior,
                    risk_source=bad_source,
                )
            assert prior_err.value.status == 422

        # Petrov example: contraindication_complaint requires evidence_ref and blocks replay
        petrov_id = uuid4()
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=petrov_id, visit_id=uuid4(), occurred_at=t1),
            has_plan_lookup=lambda _cid: False,
        )
        queue_due_campaign_messages(db, now=t_return)

        with pytest.raises(ApiError) as missing_ref_exc:
            apply_bayesian_risk_update(
                db,
                client_id=petrov_id,
                staff_id=staff_id,
                preset="contraindication_complaint",
                prior=0.58,
            )
        assert missing_ref_exc.value.status == 422

        petrov_res = apply_bayesian_risk_update(
            db,
            client_id=petrov_id,
            staff_id=staff_id,
            preset="contraindication_complaint",
            evidence_ref="knee-pain-2026-12-17",
            prior=0.58,
            now=t_return + timedelta(minutes=20),
        )
        assert petrov_res.posterior_score == pytest.approx(0.8178, abs=1e-3)
        # Risk update never flips sleeping -> active
        assert petrov_res.current_status == "sleeping"
        assert petrov_res.previous_status == "active"
        assert petrov_res.returning_since is None

        with pytest.raises(ApiError) as dup_petrov:
            apply_bayesian_risk_update(
                db,
                client_id=petrov_id,
                staff_id=staff_id,
                preset="contraindication_complaint",
                evidence_ref="knee-pain-2026-12-17",
            )
        assert dup_petrov.value.status == 409
        assert dup_petrov.value.payload["error"]["code"] == "DUPLICATE_RISK_SIGNAL"

        # Invalid bounds via service helpers raise ApiError(422)
        for bad_kwargs in [
            {"preset": "custom", "evidence_ref": "c1", "p_e_given_h": 0.0, "p_e_given_not_h": 0.0, "evidence_source": "coach"},
            {"preset": "custom", "evidence_ref": "c2", "prior": 1.0, "p_e_given_h": 0.5, "p_e_given_not_h": 0.5, "evidence_source": "coach"},
            {"preset": "custom", "evidence_ref": "c3", "p_e_given_h": 0.5, "p_e_given_not_h": 0.5, "evidence_source": "   "},
            {"preset": "unknown_preset"},
        ]:
            with pytest.raises(ApiError) as bad_exc:
                apply_bayesian_risk_update(
                    db,
                    client_id=petrov_id,
                    staff_id=staff_id,
                    **bad_kwargs,
                )
            assert bad_exc.value.status == 422


def test_risk_update_requires_confirmed_visit_baseline(engagement_session):
    missing_client_id = uuid4()
    staff_id = uuid4()

    with engagement_session() as db:
        with pytest.raises(ApiError) as prior_exc:
            set_client_risk_prior(
                db,
                client_id=missing_client_id,
                staff_id=staff_id,
                prior=0.85,
                risk_source="manual_staff",
            )
        assert prior_exc.value.status == 409
        assert prior_exc.value.payload["error"]["code"] == "NO_CONFIRMED_VISIT"

        with pytest.raises(ApiError) as bayes_exc:
            apply_bayesian_risk_update(
                db,
                client_id=missing_client_id,
                staff_id=staff_id,
                preset="return_visit_confirmed",
                prior=0.85,
            )
        assert bayes_exc.value.status == 409
        assert bayes_exc.value.payload["error"]["code"] == "NO_CONFIRMED_VISIT"


def test_attendance_lifecycle_active_sleeping_returning_and_late_visit(engagement_session, monkeypatch):
    client_id = uuid4()
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    day_14 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    t_return = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    t_late = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    t_regular = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)

    with engagement_session() as db:
        # 1. Visit 1 -> active
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t1),
            has_plan_lookup=lambda _cid: False,
        )
        summary = db.get(ActivitySummary, client_id)
        assert summary is not None
        assert summary.current_status == "active"
        assert summary.previous_status is None
        assert summary.returning_since is None
        assert effective_attendance_status(summary, t1 + timedelta(days=5)) == ("active", False)
        # Even before Beat persists sleeping, effective_attendance_status reports sleeping at 14+ days
        assert effective_attendance_status(summary, day_14) == ("sleeping", False)

        # 2. Beat tick after 14+ days marks sleeping
        queue_due_campaign_messages(db, now=day_14)
        db.refresh(summary)
        assert summary.current_status == "sleeping"
        assert summary.previous_status == "active"
        assert summary.returning_since is None
        assert effective_attendance_status(summary, day_14) == ("sleeping", False)

        # 3. Fresh return visit sets ReturningClient (previous=sleeping, current=active, returning_since=t_return)
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t_return),
            has_plan_lookup=lambda _cid: False,
        )
        db.refresh(summary)
        assert summary.current_status == "active"
        assert summary.previous_status == "sleeping"
        assert ensure_utc(summary.returning_since) == t_return
        assert effective_attendance_status(summary, t_return + timedelta(days=1)) == ("active", True)

        # 4. Late older visit does NOT alter status or returning_since
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t_late),
            has_plan_lookup=lambda _cid: False,
        )
        db.refresh(summary)
        assert ensure_utc(summary.last_visited_at) == t_return
        assert summary.current_status == "active"
        assert summary.previous_status == "sleeping"
        assert ensure_utc(summary.returning_since) == t_return
        assert effective_attendance_status(summary, t_return + timedelta(days=1)) == ("active", True)

        # 5. Subsequent regular visit 2 days later clears returning_since (is_returning=False)
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t_regular),
            has_plan_lookup=lambda _cid: False,
        )
        db.refresh(summary)
        assert summary.current_status == "active"
        assert summary.previous_status == "active"
        assert summary.returning_since is None
        assert effective_attendance_status(summary, t_regular) == ("active", False)

        # 6. Direct return visit after 14+ days even without intermediate Beat tick triggers ReturningClient
        direct_client = uuid4()
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=direct_client, visit_id=uuid4(), occurred_at=t1),
            has_plan_lookup=lambda _cid: False,
        )
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=direct_client, visit_id=uuid4(), occurred_at=day_14),
            has_plan_lookup=lambda _cid: False,
        )
        direct_summary = db.get(ActivitySummary, direct_client)
        assert direct_summary is not None
        assert direct_summary.current_status == "active"
        assert direct_summary.previous_status == "sleeping"
        assert ensure_utc(direct_summary.returning_since) == day_14
        assert effective_attendance_status(direct_summary, day_14) == ("active", True)

        # 7. SLEEPING_DAYS_THRESHOLD env override (and empty fallback) respected
        monkeypatch.setenv("SLEEPING_DAYS_THRESHOLD", "10")
        assert effective_attendance_status(summary, t_regular + timedelta(days=10)) == ("sleeping", False)
        monkeypatch.setenv("SLEEPING_DAYS_THRESHOLD", "")
        assert effective_attendance_status(summary, t_regular + timedelta(days=10)) == ("active", False)


def test_bayes_preset_repeated_evidence(engagement_session):
    assert RISK_MODEL_VERSION == "bayes_v1_reference"
    assert MANUAL_PRIOR_VERSION == "manual_prior_v1"
    assert set(RISK_EVIDENCE_PRESETS) == {"return_visit_confirmed", "contraindication_complaint"}

    client_id = uuid4()
    staff_id = uuid4()
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

    with engagement_session() as db:
        ingest_visit_confirmed(
            db,
            VisitConfirmedEvent(event_id=uuid4(), client_id=client_id, visit_id=uuid4(), occurred_at=t1),
            has_plan_lookup=lambda _cid: False,
        )
        set_client_risk_prior(
            db,
            client_id=client_id,
            staff_id=staff_id,
            prior=0.60,
            risk_source="manual_staff",
            now=t1 + timedelta(minutes=1),
        )

        # Custom likelihoods cannot override a named preset
        with pytest.raises(ApiError) as conflict_exc:
            apply_bayesian_risk_update(
                db,
                client_id=client_id,
                staff_id=staff_id,
                preset="contraindication_complaint",
                evidence_ref="ref-1",
                p_e_given_h=0.90,
            )
        assert conflict_exc.value.status == 422

        first = apply_bayesian_risk_update(
            db,
            client_id=client_id,
            staff_id=staff_id,
            preset="contraindication_complaint",
            evidence_ref="ref-1",
            now=t1 + timedelta(minutes=2),
        )
        expected = bayesian_update(0.60, 0.65, 0.20)
        assert first.posterior_score == pytest.approx(expected, abs=1e-6)
        assert first.risk_model_version == RISK_MODEL_VERSION

        # Replaying the exact same evidence_ref is rejected and leaves risk_score unchanged
        with pytest.raises(ApiError) as dup_exc:
            apply_bayesian_risk_update(
                db,
                client_id=client_id,
                staff_id=staff_id,
                preset="contraindication_complaint",
                evidence_ref="ref-1",
                now=t1 + timedelta(minutes=3),
            )
        assert dup_exc.value.status == 409
        assert dup_exc.value.payload["error"]["code"] == "DUPLICATE_RISK_SIGNAL"

        summary = db.get(ActivitySummary, client_id)
        assert summary is not None
        assert summary.risk_score == pytest.approx(expected, abs=1e-6)

