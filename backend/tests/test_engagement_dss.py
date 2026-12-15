from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

from backend.engagement import db as engagement_db
from backend.engagement.dss import (
    DSS_MODEL_VERSION,
    RETENTION_STRATEGIES,
    WEIGHT_PROFILES,
    client_enabled_channels,
    evaluate_retention_strategies,
    recommend_and_save_strategy,
)
from backend.engagement.models import DeliveryPreference, RetentionDecision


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


def test_unavailable_push_channel_excluded_before_pareto():
    result = evaluate_retention_strategies(available_channels=["inbox", "email"], weight_profile="balanced")

    excluded_by_id = {item.strategy_id: item for item in result.excluded}
    assert "MassPromoPush" in excluded_by_id
    assert excluded_by_id["MassPromoPush"].reason_code == "CHANNEL_UNAVAILABLE"
    assert excluded_by_id["MassPromoPush"].excluded is True
    assert excluded_by_id["MassPromoPush"].pareto is False
    assert "MassPromoPush" not in result.pareto_ids
    assert "MassPromoPush" not in [item.strategy_id for item in result.ranked]


def test_balanced_weights_match_report_v22_sidorov_scores():
    assert WEIGHT_PROFILES["balanced"] == {
        "c1_effect": 0.40,
        "c2_profile_fit": 0.25,
        "c3_cost_efficiency": 0.20,
        "c4_low_annoyance": 0.15,
    }
    assert len(RETENTION_STRATEGIES) == 4

    result = evaluate_retention_strategies(available_channels=["inbox", "email"], weight_profile="balanced")

    assert result.model_version == DSS_MODEL_VERSION
    assert result.pareto_ids == ["Strat_SoftReturnLightPlan", "Strat_PersonalCheckIn"]
    assert [item.strategy_id for item in result.ranked] == [
        "Strat_SoftReturnLightPlan",
        "Strat_PersonalCheckIn",
    ]
    assert result.ranked[0].rank == 1
    assert result.ranked[0].score == pytest.approx(0.8100, abs=1e-6)
    assert result.ranked[0].contributions == {
        "c1_effect": pytest.approx(0.28, abs=1e-6),
        "c2_profile_fit": pytest.approx(0.225, abs=1e-6),
        "c3_cost_efficiency": pytest.approx(0.17, abs=1e-6),
        "c4_low_annoyance": pytest.approx(0.135, abs=1e-6),
    }
    assert result.ranked[1].rank == 2
    assert result.ranked[1].score == pytest.approx(0.7125, abs=1e-6)

    by_id = {item.strategy_id: item for item in result.candidates}
    mini = by_id["Strat_MiniChallengeBonus"]
    assert mini.pareto is False
    assert mini.excluded is False
    assert "Strat_SoftReturnLightPlan" in mini.dominated_by

    assert result.recommended_strategy == "Strat_SoftReturnLightPlan"
    assert result.close_call is False
    assert result.leader_changes_under_alt_weights is True
    assert result.suggested_campaign_draft is not None
    assert result.suggested_campaign_draft.name
    assert result.suggested_campaign_draft.subject_template
    assert result.suggested_campaign_draft.body_template
    assert result.suggested_campaign_draft.channels == ["inbox", "email"]
    assert result.suggested_campaign_draft.action_path == "/app/plans/current"


def test_retention_priority_weights_swap_leader_and_flag_close_call():
    assert WEIGHT_PROFILES["retention_priority"] == {
        "c1_effect": 0.75,
        "c2_profile_fit": 0.15,
        "c3_cost_efficiency": 0.05,
        "c4_low_annoyance": 0.05,
    }

    result = evaluate_retention_strategies(
        available_channels=["inbox", "email", "push"],
        weight_profile="retention_priority",
    )

    assert [item.strategy_id for item in result.ranked] == [
        "Strat_PersonalCheckIn",
        "Strat_SoftReturnLightPlan",
        "MassPromoPush",
    ]
    assert result.pareto_ids == [
        "Strat_PersonalCheckIn",
        "Strat_SoftReturnLightPlan",
        "MassPromoPush",
    ]
    assert result.ranked[0].score == pytest.approx(0.7500, abs=1e-6)
    assert result.ranked[1].score == pytest.approx(0.7475, abs=1e-6)
    assert result.ranked[2].score == pytest.approx(0.3000, abs=1e-6)
    assert result.recommended_strategy == "Strat_PersonalCheckIn"
    assert result.close_call is True
    assert result.leader_changes_under_alt_weights is True
    assert result.excluded == []

    balanced_with_push = evaluate_retention_strategies(
        available_channels=["inbox", "email", "push"],
        weight_profile="balanced",
    )
    scores_balanced = {item.strategy_id: item.score for item in balanced_with_push.ranked}
    assert scores_balanced["MassPromoPush"] == pytest.approx(0.4250, abs=1e-6)


def test_no_enabled_channels_returns_empty_ranked_and_none_recommended():
    result = evaluate_retention_strategies(available_channels=[], weight_profile="balanced")

    assert len(result.excluded) == len(RETENTION_STRATEGIES)
    assert all(item.reason_code == "CHANNEL_UNAVAILABLE" for item in result.excluded)
    assert result.pareto_ids == []
    assert result.ranked == []
    assert result.recommended_strategy is None
    assert result.close_call is False
    assert result.leader_changes_under_alt_weights is False
    assert result.suggested_campaign_draft is None


def test_recommend_and_save_strategy_persists_reproducible_snapshot(engagement_session):
    c_default = uuid4()
    c_email = uuid4()
    c_blank_email = uuid4()
    c_none = uuid4()
    staff_id = uuid4()
    fixed_now = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)

    with engagement_session() as db:
        db.add(
            DeliveryPreference(
                client_id=c_email,
                inbox_enabled=True,
                email_enabled=True,
                email_address="client@example.com",
            )
        )
        db.add(
            DeliveryPreference(
                client_id=c_blank_email,
                inbox_enabled=True,
                email_enabled=True,
                email_address="   ",
            )
        )
        db.add(
            DeliveryPreference(
                client_id=c_none,
                inbox_enabled=False,
                email_enabled=False,
                email_address=None,
            )
        )
        db.commit()

        assert client_enabled_channels(db, c_default) == ["inbox"]
        assert client_enabled_channels(db, c_email) == ["inbox", "email"]
        assert client_enabled_channels(db, c_blank_email) == ["inbox"]
        assert client_enabled_channels(db, c_none) == []

        decision, result = recommend_and_save_strategy(
            db,
            client_id=c_default,
            staff_id=staff_id,
            weight_profile="balanced",
            now=fixed_now,
        )

        assert decision.client_id == c_default
        assert decision.staff_id == staff_id
        assert decision.weight_profile == "balanced"
        assert decision.weights == WEIGHT_PROFILES["balanced"]
        assert decision.available_channels == ["inbox"]
        assert decision.pareto_ids == ["Strat_SoftReturnLightPlan", "Strat_PersonalCheckIn"]
        assert decision.recommended_strategy == "Strat_SoftReturnLightPlan"
        assert decision.close_call is False
        assert decision.model_version == DSS_MODEL_VERSION
        assert len(decision.candidates_snapshot) == len(RETENTION_STRATEGIES)
        assert len(decision.ranked_results) == 2
        assert result.suggested_campaign_draft is not None
        assert result.suggested_campaign_draft.channels == ["inbox"]

        stored = db.scalar(select(RetentionDecision).where(RetentionDecision.id == decision.id))
        assert stored is not None
        assert stored.ranked_results[0]["strategy_id"] == "Strat_SoftReturnLightPlan"
        assert stored.ranked_results[0]["score"] == pytest.approx(0.8100, abs=1e-6)

        demo_decision, demo_result = recommend_and_save_strategy(
            db,
            client_id=c_default,
            staff_id=staff_id,
            weight_profile="retention_priority",
            include_unavailable_demo_channels=True,
            now=fixed_now,
        )
        assert demo_decision.available_channels == ["inbox", "push"]
        assert "MassPromoPush" in demo_decision.pareto_ids
        assert demo_decision.close_call is True
        assert demo_result.recommended_strategy == "Strat_PersonalCheckIn"


def test_custom_weights_scoring_and_validation():
    result = evaluate_retention_strategies(
        available_channels=["inbox", "email", "push"],
        weight_profile="custom",
        custom_weights=(0.0, 0.0, 1.0, 0.0),
    )
    assert result.recommended_strategy == "MassPromoPush"
    assert result.ranked[0].score == pytest.approx(0.95, abs=1e-6)
    assert result.leader_changes_under_alt_weights is True

    with pytest.raises(ValueError):
        evaluate_retention_strategies(available_channels=["inbox"], weight_profile="unknown")

    with pytest.raises(ValueError):
        evaluate_retention_strategies(available_channels=["inbox"], weight_profile="custom")

    with pytest.raises(ValueError):
        evaluate_retention_strategies(
            available_channels=["inbox"],
            weight_profile="custom",
            custom_weights=(0.5, 0.5, 0.1, 0.0),
        )

    with pytest.raises(ValueError):
        evaluate_retention_strategies(
            available_channels=["inbox"],
            weight_profile="custom",
            custom_weights=(-0.2, 0.6, 0.3, 0.3),
        )
