import importlib.util
import io
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import CheckConstraint, Column, MetaData, Table, Text, Uuid, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session


def _load_migration(path: str):
    spec = importlib.util.spec_from_file_location(path, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_shared_clock_calendar_days_and_engagement_alias(monkeypatch):
    from backend.clock import calendar_days, club_tz, ensure_utc, next_midnight_utc, utc_now
    from backend.engagement import clock as engagement_clock

    assert engagement_clock.absence_days is calendar_days
    assert engagement_clock.club_tz is club_tz
    assert engagement_clock.ensure_utc is ensure_utc
    assert engagement_clock.next_midnight_utc is next_midnight_utc
    assert engagement_clock.utc_now is utc_now

    monkeypatch.setenv("CLUB_TIMEZONE", "Asia/Novosibirsk")
    assert str(club_tz()) == "Asia/Novosibirsk"

    # 2026-12-01 18:00 +07:00 is 2026-12-01 11:00 UTC.
    naive_visit = datetime(2026, 12, 1, 11, 0)
    # 2026-12-10 23:59 +07:00 is 2026-12-10 16:59 UTC -> 9 calendar days.
    day9_end = datetime(2026, 12, 10, 16, 59, tzinfo=timezone.utc)
    # 2026-12-11 00:00 +07:00 is 2026-12-10 17:00 UTC -> 10 calendar days.
    day10_start = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)

    assert calendar_days(naive_visit, day9_end) == 9
    assert calendar_days(naive_visit, day10_start) == 10
    assert calendar_days(day10_start, naive_visit) == 0
    assert next_midnight_utc(10, naive_visit) == day10_start
    assert utc_now(day9_end) == day9_end

    monkeypatch.setenv("CLUB_TIMEZONE", "Europe/Moscow")
    # 2026-12-10 20:59 UTC is 2026-12-10 23:59 +03:00; 21:00 UTC is 2026-12-11 00:00 +03:00.
    visit_msk = datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc)
    assert calendar_days(visit_msk, datetime(2026, 12, 10, 20, 59, tzinfo=timezone.utc)) == 9
    assert calendar_days(visit_msk, datetime(2026, 12, 10, 21, 0, tzinfo=timezone.utc)) == 10


def _sample_versions():
    return {
        "context_version": uuid4(),
        "profile_version": uuid4(),
        "catalog_version": "cat-1",
        "template_version": "tpl-1",
        "evaluation_policy_version": "pol-1",
    }


def _sample_saved_option():
    return {
        "option_id": uuid4(),
        "template_key": "t1",
        "template_level": "beginner",
        "sessions": [
            {
                "weekday": 1,
                "estimated_total_minutes": 25,
                "overhead_minutes": 5,
                "positions": [
                    {
                        "exercise_iri": "urn:ex:1",
                        "display_name": "Приседания",
                        "slot_focus": "legs",
                        "estimated_position_minutes": 10,
                        "prescription": {"kind": "reps", "sets": 3, "reps": 8},
                    }
                ],
            }
        ],
        "explanation": {
            "preferred_session_minutes": 30,
            "total_preference_distance": 5,
            "template_level_distance": 0,
        },
    }


def _sample_load_change():
    return {
        "item_id": uuid4(),
        "exercise_iri": "urn:ex:1",
        "display_name": "Приседания",
        "before": {"kind": "reps", "sets": 3, "reps": 10},
        "after": {"kind": "reps", "sets": 3, "reps": 7},
    }


def test_soft_return_plan_contract_validation_and_json_compat():
    from backend.plan_contract import GenerateRequest, PlanRequestResult, SoftReturnDetails

    req = GenerateRequest(mode="soft_return", base_plan_version_id=uuid4(), break_days=10, rpe=7)
    assert req.break_days == 10
    assert req.rpe == 7

    with pytest.raises(ValidationError):
        GenerateRequest(mode="soft_return", base_plan_version_id=uuid4(), break_days=0)
    with pytest.raises(ValidationError):
        GenerateRequest(mode="soft_return", base_plan_version_id=uuid4(), break_days=366)
    with pytest.raises(ValidationError):
        GenerateRequest(mode="soft_return", base_plan_version_id=uuid4(), rpe=0)
    with pytest.raises(ValidationError):
        GenerateRequest(mode="soft_return", base_plan_version_id=uuid4(), rpe=11)

    details_ready = SoftReturnDetails(
        model_version="mamdani_v1_rule_based",
        base_version_no=1,
        break_days=10,
        break_days_source="explicit",
        rpe=7,
        rpe_source="explicit",
        k_load=0.72,
        activated_rules=[{"rule": "R5", "strength": 0.4}],
        reason_codes=["SOFT_RETURN_APPLIED"],
        changes=[_sample_load_change()],
    )
    ready_res = PlanRequestResult(
        request_id=uuid4(),
        mode="soft_return",
        base_plan_version_id=uuid4(),
        status="options_ready",
        options=[_sample_saved_option()],
        diagnostics=[],
        review=None,
        input_versions=_sample_versions(),
        soft_return=details_ready,
    )
    assert ready_res.soft_return is not None
    assert "soft_return" in ready_res.model_dump(mode="json")

    for empty_status, reason in [("no_options", "NO_SOFT_RETURN_REDUCTION_NEEDED"), ("needs_info", "BREAK_DAYS_REQUIRED")]:
        empty_res = PlanRequestResult(
            request_id=uuid4(),
            mode="soft_return",
            base_plan_version_id=uuid4(),
            status=empty_status,
            options=[],
            diagnostics=[],
            review=None,
            input_versions=_sample_versions(),
            soft_return=SoftReturnDetails(
                model_version="mamdani_v1_rule_based",
                base_version_no=1,
                break_days=None if empty_status == "needs_info" else 2,
                break_days_source=None if empty_status == "needs_info" else "explicit",
                rpe=None,
                rpe_source=None,
                k_load=None if empty_status == "needs_info" else 1.0,
                activated_rules=[],
                reason_codes=[reason],
                changes=[],
            ),
        )
        assert empty_res.status == empty_status

    # Existing modes omit soft_return from serialized JSON when None
    new_plan_res = PlanRequestResult(
        request_id=uuid4(),
        mode="new_plan",
        status="options_ready",
        options=[_sample_saved_option()],
        diagnostics=[],
        review=None,
        input_versions=_sample_versions(),
    )
    assert "soft_return" not in new_plan_res.model_dump(mode="json")

    # Reject review != None on soft_return
    with pytest.raises(ValidationError):
        PlanRequestResult(
            request_id=uuid4(),
            mode="soft_return",
            base_plan_version_id=uuid4(),
            status="no_options",
            options=[],
            diagnostics=[],
            review={"review_request_id": uuid4(), "status": "open", "reason_code": "X"},
            input_versions=_sample_versions(),
            soft_return=SoftReturnDetails(
                model_version="mamdani_v1_rule_based",
                base_version_no=1,
                reason_codes=["X"],
                changes=[],
            ),
        )

    # Reject options_ready with empty changes
    with pytest.raises(ValidationError):
        PlanRequestResult(
            request_id=uuid4(),
            mode="soft_return",
            base_plan_version_id=uuid4(),
            status="options_ready",
            options=[_sample_saved_option()],
            diagnostics=[],
            review=None,
            input_versions=_sample_versions(),
            soft_return=SoftReturnDetails(
                model_version="mamdani_v1_rule_based",
                base_version_no=1,
                reason_codes=[],
                changes=[],
            ),
        )

    # Reject soft_return=None when mode="soft_return"
    with pytest.raises(ValidationError):
        PlanRequestResult(
            request_id=uuid4(),
            mode="soft_return",
            base_plan_version_id=uuid4(),
            status="no_options",
            options=[],
            diagnostics=[],
            review=None,
            input_versions=_sample_versions(),
            soft_return=None,
        )

    # Reject soft_return details on non-soft_return mode
    with pytest.raises(ValidationError):
        PlanRequestResult(
            request_id=uuid4(),
            mode="new_plan",
            status="options_ready",
            options=[_sample_saved_option()],
            diagnostics=[],
            review=None,
            input_versions=_sample_versions(),
            soft_return=details_ready,
        )


def test_engagement_0002_upgrade_downgrade_and_orm_constraints(tmp_path, monkeypatch):
    from backend.engagement import db as engagement_db
    from backend.engagement.models import ActivitySummary, RetentionDecision, RiskUpdate

    db_file = tmp_path / "engagement_0002.db"
    monkeypatch.setenv("ENGAGEMENT_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    if engagement_db.engine.cache_info().currsize:
        engagement_db.engine().dispose()
    engagement_db.engine.cache_clear()

    cfg = Config("backend/engagement/alembic.ini")
    try:
        command.upgrade(cfg, "head")
        eng = engagement_db.engine()
        insp = inspect(eng)
        assert {"activity_summaries", "risk_updates", "retention_decisions"}.issubset(set(insp.get_table_names()))

        summary_cols = {c["name"] for c in insp.get_columns("activity_summaries")}
        assert {
            "current_status",
            "previous_status",
            "returning_since",
            "risk_source",
            "risk_model_version",
            "risk_updated_at",
        }.issubset(summary_cols)
        summary_indexes = {idx["name"] for idx in insp.get_indexes("activity_summaries")}
        assert "ix_activity_summaries_next_check" in summary_indexes

        risk_uniques = {uc["name"]: uc["column_names"] for uc in insp.get_unique_constraints("risk_updates")}
        assert risk_uniques["uq_risk_updates_client_evidence"] == ["client_id", "evidence_key"]

        decision_cols = {c["name"] for c in insp.get_columns("retention_decisions")}
        assert {
            "id",
            "client_id",
            "staff_id",
            "weight_profile",
            "weights",
            "available_channels",
            "candidates_snapshot",
            "pareto_ids",
            "ranked_results",
            "recommended_strategy",
            "close_call",
            "model_version",
            "created_at",
        }.issubset(decision_cols)

        # Exercise ORM inserts & constraints
        now = datetime.now(timezone.utc)
        cid = uuid4()
        sid = uuid4()
        with engagement_db.Session() as db:
            summary = ActivitySummary(
                client_id=cid,
                last_visit_id=uuid4(),
                last_visited_at=now,
                absence_period_key="p1",
                next_check_at=now + timedelta(days=1),
            )
            db.add(summary)
            db.flush()
            assert summary.current_status == "active"

            db.add(
                RiskUpdate(
                    client_id=cid,
                    staff_id=sid,
                    operation="bayesian_update",
                    evidence_key="return_visit:p1",
                    prior_score=0.85,
                    posterior_score=0.5484,
                    p_e_given_h=0.15,
                    p_e_given_not_h=0.70,
                    evidence_source="return_visit_confirmed",
                    model_version="bayes_v1_reference",
                )
            )
            db.add(
                RetentionDecision(
                    client_id=cid,
                    staff_id=sid,
                    weight_profile="balanced",
                    weights={"c1_effect": 0.4, "c2_profile_fit": 0.25, "c3_cost_efficiency": 0.2, "c4_low_annoyance": 0.15},
                    available_channels=["inbox"],
                    candidates_snapshot=[],
                    pareto_ids=["Strat_SoftReturnLightPlan"],
                    ranked_results=[],
                    recommended_strategy="Strat_SoftReturnLightPlan",
                    model_version="retention_dss_v1",
                )
            )
            db.commit()

        # Duplicate (client_id, evidence_key) fails
        with engagement_db.Session() as db:
            db.add(
                RiskUpdate(
                    client_id=cid,
                    staff_id=sid,
                    operation="bayesian_update",
                    evidence_key="return_visit:p1",
                    prior_score=0.5484,
                    posterior_score=0.4,
                    p_e_given_h=0.15,
                    p_e_given_not_h=0.70,
                    evidence_source="return_visit_confirmed",
                    model_version="bayes_v1_reference",
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

        # Invalid current_status rejected by CHECK constraint
        with engagement_db.Session() as db:
            db.add(
                ActivitySummary(
                    client_id=uuid4(),
                    last_visit_id=uuid4(),
                    last_visited_at=now,
                    absence_period_key="p2",
                    next_check_at=now + timedelta(days=1),
                    current_status="unknown_status",
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

        # Clear rows and downgrade 0002 -> 0001 -> upgrade head
        with engagement_db.Session() as db:
            db.execute(text("DELETE FROM retention_decisions"))
            db.execute(text("DELETE FROM risk_updates"))
            db.execute(text("DELETE FROM activity_summaries"))
            db.commit()

        command.downgrade(cfg, "0001")
        insp_0001 = inspect(engagement_db.engine())
        assert "risk_updates" not in set(insp_0001.get_table_names())
        assert "retention_decisions" not in set(insp_0001.get_table_names())
        cols_0001 = {c["name"] for c in insp_0001.get_columns("activity_summaries")}
        assert "current_status" not in cols_0001
        assert "ix_activity_summaries_next_check" in {
            idx["name"] for idx in insp_0001.get_indexes("activity_summaries")
        }

        command.upgrade(cfg, "head")
        insp_reup = inspect(engagement_db.engine())
        assert {"risk_updates", "retention_decisions"}.issubset(set(insp_reup.get_table_names()))
    finally:
        if engagement_db.engine.cache_info().currsize:
            engagement_db.engine().dispose()
        engagement_db.engine.cache_clear()


def test_training_0009_soft_return_migration_and_orm_constraints(tmp_path, monkeypatch):
    from backend.training import db as training_db
    from backend.training import visit_models, workout_models  # noqa: F401
    from backend.training.models import Base as TrainingBase, Plan, PlanOption, PlanRequest, PlanVersion

    cfg = Config("backend/training/alembic.ini")
    script = ScriptDirectory.from_config(cfg)
    assert script.get_revision("0009") is not None
    assert script.get_current_head() == "0010"

    m0009 = _load_migration("backend/training/migrations/versions/0009_soft_return.py")
    assert m0009.revision == "0009"
    assert m0009.down_revision == "0008"

    # Build an 0008-equivalent plan_requests schema on SQLite and run Alembic 0009 upgrade -> downgrade -> upgrade
    db_file = tmp_path / "training_0009.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(training_db, "engine", lambda: engine)
    try:
        meta = MetaData()
        Table("plan_review_requests", meta, Column("id", Uuid(), primary_key=True))
        Table("plan_versions", meta, Column("id", Uuid(), primary_key=True))
        Table("plan_items", meta, Column("id", Uuid(), primary_key=True))
        Table("workout_sessions", meta, Column("id", Uuid(), primary_key=True))
        Table("plan_options", meta, Column("id", Uuid(), primary_key=True), Column("request_id", Uuid()))
        Table(
            "plan_requests",
            meta,
            Column("id", Uuid(), primary_key=True),
            Column("client_id", Uuid(), nullable=False),
            Column("initiated_by", Uuid(), nullable=False),
            Column("mode", Text(), nullable=False),
            Column("context_snapshot", JSONB()),
            Column("input_versions", JSONB(), nullable=False),
            Column("result_status", Text(), nullable=False),
            Column("diagnostics", JSONB(), nullable=False),
            Column("review_request_id", Uuid()),
            Column("confirmed_option_id", Uuid()),
            Column("base_plan_version_id", Uuid()),
            Column("item_id", Uuid()),
            Column("workout_id", Uuid()),
            Column("load_adjustment_snapshot", JSONB()),
            CheckConstraint(
                "(((mode = 'new_plan' AND base_plan_version_id IS NULL AND item_id IS NULL) OR "
                "(mode = 'replace_item' AND base_plan_version_id IS NOT NULL AND item_id IS NOT NULL)) "
                "AND workout_id IS NULL AND load_adjustment_snapshot IS NULL) OR "
                "(mode = 'adjust_load' AND base_plan_version_id IS NOT NULL AND item_id IS NULL "
                "AND workout_id IS NOT NULL AND load_adjustment_snapshot IS NOT NULL)",
                name="ck_plan_request_mode_fields",
            ),
            CheckConstraint(
                "(mode <> 'adjust_load' AND result_status IN ('options_ready', 'no_options', 'review_required')) OR "
                "(mode = 'adjust_load' AND result_status IN ('options_ready', 'no_options', 'needs_info'))",
                name="plan_requests_result_status_check",
            ),
        )
        meta.create_all(engine)

        command.stamp(cfg, "0008")
        command.upgrade(cfg, "head")

        with engine.begin() as conn:
            cols = {col["name"]: col for col in inspect(conn).get_columns("plan_requests")}
            assert "soft_return_snapshot" in cols
            assert cols["soft_return_snapshot"]["nullable"] is True

            req_id = uuid4().hex
            ver_id = uuid4().hex
            wid = uuid4().hex
            cid = uuid4().hex
            # Valid soft_return row succeeds
            conn.execute(
                text(
                    "INSERT INTO plan_requests "
                    "(id, client_id, initiated_by, mode, input_versions, result_status, diagnostics, "
                    "base_plan_version_id, soft_return_snapshot) "
                    "VALUES (:id, :cid, :cid, 'soft_return', '{}', 'needs_info', '[]', :ver, '{\"k_load\": null}')"
                ),
                {"id": req_id, "cid": cid, "ver": ver_id},
            )
            # Valid adjust_load row still succeeds
            conn.execute(
                text(
                    "INSERT INTO plan_requests "
                    "(id, client_id, initiated_by, mode, input_versions, result_status, diagnostics, "
                    "base_plan_version_id, workout_id, load_adjustment_snapshot) "
                    "VALUES (:id, :cid, :cid, 'adjust_load', '{}', 'needs_info', '[]', :ver, :wid, '{}')"
                ),
                {"id": uuid4().hex, "cid": cid, "ver": ver_id, "wid": wid},
            )

            # Invalid: soft_return with review_required rejected by plan_requests_result_status_check
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO plan_requests "
                            "(id, client_id, initiated_by, mode, input_versions, result_status, diagnostics, "
                            "base_plan_version_id, soft_return_snapshot) "
                            "VALUES (:id, :cid, :cid, 'soft_return', '{}', 'review_required', '[]', :ver, '{}')"
                        ),
                        {"id": uuid4().hex, "cid": cid, "ver": ver_id},
                    )

            # Invalid: soft_return without soft_return_snapshot rejected by ck_plan_request_mode_fields
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO plan_requests "
                            "(id, client_id, initiated_by, mode, input_versions, result_status, diagnostics, "
                            "base_plan_version_id, soft_return_snapshot) "
                            "VALUES (:id, :cid, :cid, 'soft_return', '{}', 'options_ready', '[]', :ver, NULL)"
                        ),
                        {"id": uuid4().hex, "cid": cid, "ver": ver_id},
                    )

            # Invalid: new_plan with soft_return_snapshot rejected by ck_plan_request_mode_fields
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO plan_requests "
                            "(id, client_id, initiated_by, mode, input_versions, result_status, diagnostics, "
                            "soft_return_snapshot) "
                            "VALUES (:id, :cid, :cid, 'new_plan', '{}', 'options_ready', '[]', '{}')"
                        ),
                        {"id": uuid4().hex, "cid": cid},
                    )

        # Downgrade blocked while soft_return row exists
        with pytest.raises(RuntimeError, match="soft"):
            command.downgrade(cfg, "0008")

        # Removing soft_return row allows downgrade to 0008 and re-upgrade to 0009
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM plan_requests WHERE mode = 'soft_return'"))
        command.downgrade(cfg, "0008")
        assert "soft_return_snapshot" not in {c["name"] for c in inspect(engine).get_columns("plan_requests")}

        command.upgrade(cfg, "head")
        assert "soft_return_snapshot" in {c["name"] for c in inspect(engine).get_columns("plan_requests")}
    finally:
        engine.dispose()

    # Verify PostgreSQL offline SQL compilation of 0009_soft_return.py
    pg_buf = io.StringIO()
    pg_ctx = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": pg_buf},
    )
    with Operations.context(pg_ctx):
        m0009.upgrade()
    joined_sql = pg_buf.getvalue()
    assert "ALTER TABLE plan_requests ADD COLUMN soft_return_snapshot JSONB" in joined_sql
    assert "ck_plan_request_mode_fields" in joined_sql
    assert "plan_requests_result_status_check" in joined_sql

    # Verify Training ORM PlanRequest model supports soft_return cleanly on SQLite
    orm_engine = create_engine("sqlite://")
    try:
        TrainingBase.metadata.create_all(orm_engine)
        with Session(orm_engine) as db:
            cid = uuid4()
            plan = Plan(id=uuid4(), client_id=cid)
            init_req = PlanRequest(
                id=uuid4(),
                client_id=cid,
                initiated_by=cid,
                mode="new_plan",
                input_versions={},
                result_status="options_ready",
                diagnostics=[],
            )
            opt = PlanOption(
                id=uuid4(),
                request_id=init_req.id,
                rank=1,
                template_key="t",
                template_level="beginner",
                snapshot=[],
                explanation={},
            )
            ver = PlanVersion(
                id=uuid4(),
                plan_id=plan.id,
                version_no=1,
                source_option_id=opt.id,
                status="active",
                input_versions={},
            )
            db.add_all([plan, init_req, opt, ver])
            db.flush()

            sr_req = PlanRequest(
                id=uuid4(),
                client_id=cid,
                initiated_by=cid,
                mode="soft_return",
                base_plan_version_id=ver.id,
                input_versions={},
                result_status="options_ready",
                diagnostics=[],
                soft_return_snapshot={"k_load": 0.72},
            )
            db.add(sr_req)
            db.commit()
            assert db.get(PlanRequest, sr_req.id).soft_return_snapshot == {"k_load": 0.72}
    finally:
        orm_engine.dispose()
