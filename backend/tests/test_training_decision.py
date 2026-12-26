import json
from pathlib import Path
from uuid import uuid4

import pytest

from backend.plan_contract import (
    Candidate,
    CatalogEvaluation,
    DecisionSummary,
    Evidence,
    Explanation,
    PlanAnswers,
    PlanContext,
    PlanOption,
    PlanPosition,
    PlanRequestResult,
    PlanSession,
    RepeatedPrescription,
    TrainingProfile,
)
from backend.training.calculation import rank
from backend.training.decision import (
    DECISION_POLICY_VERSION,
    ahp_weights,
    attach_replacement_decision_notes,
    rank_plan_options,
)
from backend.training.replacement import calculate_replacement


def _make_context(
    *,
    preferred_session_minutes: int | None = 25,
    max_session_minutes: int = 50,
    training_level: str = "beginner",
) -> PlanContext:
    return PlanContext(
        client_id=uuid4(),
        readiness="ready",
        context_version=uuid4(),
        revision_id=uuid4(),
        profile_version=uuid4(),
        profile=TrainingProfile(training_level=training_level),
        answers=PlanAnswers(
            goal_code="lower_body_strength",
            sessions_per_week=2,
            available_weekdays=[2, 5],
            max_session_minutes=max_session_minutes,
            preferred_session_minutes=preferred_session_minutes,
            available_equipment_ids=[],
            limitations_status="none_confirmed",
            limitation_iris=[],
        ),
    )


def _make_option(
    *,
    template_key: str,
    template_level: str,
    minutes: int,
    exercise_iri: str,
    context: PlanContext,
) -> PlanOption:
    levels = ("beginner", "intermediate", "experienced")
    preferred = context.answers.preferred_session_minutes
    level_dist = abs(levels.index(template_level) - levels.index(context.profile.training_level))
    pos = PlanPosition(
        exercise_iri=exercise_iri,
        display_name=template_key,
        slot_focus="lower_body_strength",
        estimated_position_minutes=max(1, minutes - 3),
        prescription=RepeatedPrescription(kind="reps", sets=3, reps=8, rest_seconds=60),
    )
    sessions = [
        PlanSession(weekday=day, estimated_total_minutes=minutes, overhead_minutes=3, positions=[pos])
        for day in (2, 5)
    ]
    return PlanOption(
        template_key=template_key,
        template_level=template_level,
        sessions=sessions,
        explanation=Explanation(
            preferred_session_minutes=preferred,
            total_preference_distance=None if preferred is None else abs(minutes - preferred) * len(sessions),
            template_level_distance=level_dist,
        ),
    )


def test_ahp_weights_and_valid_matrix():
    weights = ahp_weights([[1, 2], [0.5, 1]])
    assert len(weights) == 2
    assert weights[0] == pytest.approx(2 / 3, rel=1e-6)
    assert weights[1] == pytest.approx(1 / 3, rel=1e-6)
    assert sum(weights) == pytest.approx(1.0, abs=1e-9)

    alt = ahp_weights([[1, 0.5], [2, 1]])
    assert alt[0] == pytest.approx(1 / 3, rel=1e-6)
    assert alt[1] == pytest.approx(2 / 3, rel=1e-6)

    assert ahp_weights([[1]]) == pytest.approx((1.0,), abs=1e-9)

    consistent_3x3 = ahp_weights([[1, 2, 4], [0.5, 1, 2], [0.25, 0.5, 1]])
    assert consistent_3x3 == pytest.approx((4 / 7, 2 / 7, 1 / 7), rel=1e-6)
    assert sum(consistent_3x3) == pytest.approx(1.0, abs=1e-9)

    invalid_matrices = [
        [],
        [[1, 2]],
        [[1, 0], [0, 1]],
        [[1, -2], [-0.5, 1]],
        [[2, 2], [0.5, 1]],
        [[1, 2], [2, 1]],
        [[1, float("nan")], [1, 1]],
        [[1, float("inf")], [0, 1]],
        [[True, 2], [0.5, 1]],
        # Cyclic 3x3 matrix with CR >> 0.10
        [[1, 9, 1 / 9], [1 / 9, 1, 9], [9, 1 / 9, 1]],
    ]
    for bad in invalid_matrices:
        with pytest.raises(ValueError):
            ahp_weights(bad)


def test_pareto_dominated_and_tie():
    context = _make_context(preferred_session_minutes=20, max_session_minutes=40, training_level="beginner")

    # 3 mutually non-dominated options + 1 strictly dominated option
    nd_fast_exp = _make_option(
        template_key="nd_fast_exp",
        template_level="experienced",  # level_cost = 1.0
        minutes=20,  # dur_cost = 0.0
        exercise_iri="urn:ex:1",
        context=context,
    )
    nd_mid_int = _make_option(
        template_key="nd_mid_int",
        template_level="intermediate",  # level_cost = 0.5
        minutes=30,  # dur_cost = 10/40 = 0.25
        exercise_iri="urn:ex:2",
        context=context,
    )
    nd_slow_beg = _make_option(
        template_key="nd_slow_beg",
        template_level="beginner",  # level_cost = 0.0
        minutes=40,  # dur_cost = 20/40 = 0.5
        exercise_iri="urn:ex:3",
        context=context,
    )
    dominated = _make_option(
        template_key="dominated_opt",
        template_level="intermediate",  # level_cost = 0.5
        minutes=40,  # dur_cost = 0.5 -> dominated by nd_mid_int (0.25, 0.5) and nd_slow_beg (0.5, 0.0)
        exercise_iri="urn:ex:4",
        context=context,
    )

    ranked = rank_plan_options([dominated, nd_slow_beg, nd_fast_exp, nd_mid_int], context)
    assert len(ranked) == 3
    assert "dominated_opt" not in [opt.template_key for opt in ranked]
    assert all(opt.explanation.ranking_source == "dss" for opt in ranked)
    assert all(isinstance(opt.explanation.decision, DecisionSummary) for opt in ranked)
    assert all(opt.explanation.decision.pareto is True for opt in ranked)
    assert all(opt.explanation.decision.pareto_excluded_count == 1 for opt in ranked)
    assert all(opt.explanation.decision.policy_version == DECISION_POLICY_VERSION for opt in ranked)

    # Fewer than 3 non-dominated options: non-dominated ranks first, dominated backfills with pareto=False
    best = _make_option(
        template_key="best",
        template_level="beginner",
        minutes=20,  # (0.0, 0.0)
        exercise_iri="urn:ex:a",
        context=context,
    )
    worse = _make_option(
        template_key="worse",
        template_level="beginner",
        minutes=35,  # (0.375, 0.0) -> dominated by best
        exercise_iri="urn:ex:b",
        context=context,
    )
    backfilled = rank_plan_options([worse, best], context)
    assert [opt.template_key for opt in backfilled] == ["best", "worse"]
    assert backfilled[0].explanation.decision.pareto is True
    assert backfilled[1].explanation.decision.pareto is False
    assert backfilled[0].explanation.decision.pareto_excluded_count == 0
    assert backfilled[1].explanation.decision.pareto_excluded_count == 0

    # Ties break deterministically via existing rank()
    tie_b = _make_option(
        template_key="tpl_b",
        template_level="intermediate",
        minutes=30,
        exercise_iri="urn:ex:t2",
        context=context,
    )
    tie_a = _make_option(
        template_key="tpl_a",
        template_level="intermediate",
        minutes=30,
        exercise_iri="urn:ex:t1",
        context=context,
    )
    tied = rank_plan_options([tie_b, tie_a], context)
    assert [opt.template_key for opt in tied] == [opt.template_key for opt in sorted([tie_b, tie_a], key=rank)]
    assert [opt.template_key for opt in tied] == ["tpl_a", "tpl_b"]


def test_missing_preferred_uses_level_only():
    context = _make_context(preferred_session_minutes=None, max_session_minutes=45, training_level="beginner")
    opt_beginner = _make_option(
        template_key="beg_long",
        template_level="beginner",
        minutes=40,
        exercise_iri="urn:ex:beg",
        context=context,
    )
    opt_intermediate = _make_option(
        template_key="int_short",
        template_level="intermediate",
        minutes=20,
        exercise_iri="urn:ex:int",
        context=context,
    )

    ranked = rank_plan_options([opt_intermediate, opt_beginner], context)
    assert [opt.template_key for opt in ranked] == ["beg_long", "int_short"]
    first_dec = ranked[0].explanation.decision
    second_dec = ranked[1].explanation.decision

    assert first_dec.weights == {"level_distance": pytest.approx(1.0)}
    assert set(first_dec.criteria.keys()) == {"level_distance"}
    assert set(first_dec.contributions.keys()) == {"level_distance"}
    assert "duration_distance" not in first_dec.criteria
    assert first_dec.score == pytest.approx(1.0)
    assert first_dec.alternate_score == pytest.approx(1.0)
    assert first_dec.leader_changes is False
    assert first_dec.pareto is True

    assert second_dec.weights == {"level_distance": pytest.approx(1.0)}
    assert second_dec.criteria == {"level_distance": pytest.approx(0.5)}
    assert second_dec.score == pytest.approx(0.5)
    assert second_dec.alternate_score == pytest.approx(0.5)
    assert second_dec.pareto is False


def test_weight_change_can_change_leader_without_changing_pareto():
    context = _make_context(preferred_session_minutes=25, max_session_minutes=50, training_level="beginner")
    # Option A: dur_cost = 0.0, level_cost = 0.5 -> primary 5/6 (0.833333), alt 2/3 (0.666667)
    opt_a = _make_option(
        template_key="opt_a",
        template_level="intermediate",
        minutes=25,
        exercise_iri="urn:ex:a",
        context=context,
    )
    # Option B: dur_cost = 20/50 = 0.4, level_cost = 0.0 -> primary 11/15 (0.733333), alt 13/15 (0.866667)
    opt_b = _make_option(
        template_key="opt_b",
        template_level="beginner",
        minutes=45,
        exercise_iri="urn:ex:b",
        context=context,
    )

    ranked = rank_plan_options([opt_b, opt_a], context)
    assert [opt.template_key for opt in ranked] == ["opt_a", "opt_b"]
    dec_a = ranked[0].explanation.decision
    dec_b = ranked[1].explanation.decision

    assert dec_a.pareto is True
    assert dec_b.pareto is True
    assert dec_a.leader_changes is True
    assert dec_b.leader_changes is True
    assert dec_a.score > dec_b.score
    assert dec_b.alternate_score > dec_a.alternate_score
    assert dec_a.score == pytest.approx(5 / 6, abs=1e-5)
    assert dec_a.alternate_score == pytest.approx(2 / 3, abs=1e-5)
    assert dec_b.score == pytest.approx(11 / 15, abs=1e-5)
    assert dec_b.alternate_score == pytest.approx(13 / 15, abs=1e-5)


def test_ml_order_unchanged_by_decision_explanation(monkeypatch, tmp_path):
    monkeypatch.setenv("ML_MODEL_DIR", str(tmp_path))
    context = _make_context(preferred_session_minutes=30, max_session_minutes=44, training_level="beginner")

    # 1) Direct test: attach_replacement_decision_notes never reorders or drops even dominated options
    opt_dom = _make_option(template_key="dom", template_level="experienced", minutes=44, exercise_iri="urn:ex:1", context=context)
    opt_mid = _make_option(template_key="mid", template_level="intermediate", minutes=35, exercise_iri="urn:ex:2", context=context)
    opt_best = _make_option(template_key="best", template_level="beginner", minutes=30, exercise_iri="urn:ex:3", context=context)
    opt_extra = _make_option(template_key="extra", template_level="beginner", minutes=32, exercise_iri="urn:ex:4", context=context)
    for opt in (opt_dom, opt_mid, opt_best, opt_extra):
        opt.explanation.ranking_source = "ml"

    input_order = [opt_dom, opt_mid, opt_best, opt_extra]
    annotated = attach_replacement_decision_notes(input_order, context)
    assert [opt.template_key for opt in annotated] == ["dom", "mid", "best", "extra"]
    assert all(opt.explanation.ranking_source == "ml" for opt in annotated)
    assert annotated[0].explanation.decision.pareto is False
    assert annotated[2].explanation.decision.pareto is True
    assert all(opt.explanation.decision.pareto_excluded_count == 0 for opt in annotated)

    # 2) End-to-end calculate_replacement with fallback and with ML model
    evidence = Evidence(state="confirmed_for_scope", profile_scope="none_confirmed", covered_limitation_iris=[])

    def cand(iri: str, minutes: int) -> Candidate:
        return Candidate(
            exercise_iri=iri,
            exercise_focus="lower_body_strength",
            estimated_position_minutes=minutes,
            required_equipment_ids=[],
            known_contraindication_iris=[],
            is_catalog_verified=True,
            evidence=evidence,
        )

    catalog = CatalogEvaluation(
        catalog_version="test",
        source="synthetic",
        unknown_iris=[],
        candidates=[
            cand("orig", 12),
            cand("short", 17),
            cand("near", 22),
            cand("med", 25),
            cand("long", 30),
        ],
    )
    orig_pos = PlanPosition(
        exercise_iri="orig",
        slot_focus="lower_body_strength",
        estimated_position_minutes=12,
        prescription=RepeatedPrescription(kind="reps", sets=2, reps=8),
    )
    sessions = [
        PlanSession(weekday=day, estimated_total_minutes=15, overhead_minutes=3, positions=[orig_pos])
        for day in (2, 5)
    ]

    fallback_result = calculate_replacement(context, sessions, 0, 0, catalog)
    assert all(opt.explanation.ranking_source == "fallback" for opt in fallback_result.options)
    assert all(opt.explanation.decision is not None for opt in fallback_result.options)
    assert [opt.sessions[0].positions[0].exercise_iri for opt in fallback_result.options] == ["med", "long", "near"]

    artifact = {
        "schema_version": 3,
        "kind": "replacement",
        "model_version": "test-replacement-v3",
        "data_source": "synthetic_v1",
        "trained_at": "2026-12-15T00:00:00Z",
        "data_as_of": "2026-12-14T00:00:00Z",
        "feature_names": ["duration_distance", "level_distance", "candidate_minutes", "max_minutes", "is_cardio"],
        "impute": [0, 0, 0, 0, 0],
        "mean": [0, 0, 0, 0, 0],
        "scale": [1, 1, 1, 1, 1],
        "coef": [0, 0, -0.5, 0, 0],  # Prefers shorter candidate_minutes, reversing duration closeness
        "intercept": 0,
    }
    (tmp_path / "replacement.json").write_text(json.dumps(artifact))
    ml_result = calculate_replacement(context, sessions, 0, 0, catalog)
    assert [opt.sessions[0].positions[0].exercise_iri for opt in ml_result.options] == ["short", "near", "med"]
    assert all(opt.explanation.ranking_source == "ml" for opt in ml_result.options)
    assert all(opt.explanation.decision is not None for opt in ml_result.options)
    assert all(opt.explanation.decision.pareto_excluded_count == 0 for opt in ml_result.options)


def test_old_snapshot_without_dss_fields_replays():
    legacy_payload = {
        "preferred_session_minutes": 25,
        "total_preference_distance": 10,
        "template_level_distance": 0,
    }
    explanation = Explanation.model_validate(legacy_payload)
    assert explanation.ranking_source is None
    assert explanation.decision is None
    assert explanation.model_dump() == legacy_payload

    examples = json.loads(Path("tests/fixtures/plan-responses.json").read_text())
    ready = PlanRequestResult.model_validate(examples["options_ready"])
    assert len(ready.options) == 2
    assert all(opt.explanation.decision is None for opt in ready.options)
    assert all(opt.explanation.ranking_source is None for opt in ready.options)


def test_calculate_plan_attaches_dss_and_roundtrips_snapshot(fixtures):
    from backend.tests.test_plan_calculation import inputs
    from backend.training.calculation import calculate_plan

    result = calculate_plan(*inputs(fixtures, preferred_session_minutes=25))
    assert result.status == "options_ready"
    assert [opt.sessions[0].estimated_total_minutes for opt in result.options] == [25, 35]
    assert all(opt.explanation.ranking_source == "dss" for opt in result.options)
    assert result.options[0].explanation.decision.pareto is True
    assert result.options[0].explanation.decision.score == pytest.approx(1.0)
    assert result.options[1].explanation.decision.pareto is False
    assert result.options[1].explanation.decision.score == pytest.approx(1.0 - (2 / 3) * (10 / 35), abs=1e-5)

    for opt in result.options:
        dec = opt.explanation.decision
        assert sum(dec.weights.values()) == pytest.approx(1.0, abs=1e-5)
        assert sum(dec.contributions.values()) == pytest.approx(dec.score, abs=1e-5)
        dumped = opt.explanation.model_dump(mode="json")
        replayed = Explanation.model_validate(dumped)
        assert replayed == opt.explanation

    assert rank_plan_options([], _make_context()) == []
    assert attach_replacement_decision_notes([], _make_context()) == []

