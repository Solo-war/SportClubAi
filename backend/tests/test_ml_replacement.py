import json
from copy import deepcopy
from datetime import datetime, UTC
from uuid import uuid4

import pytest

from backend.plan_contract import (
    Candidate, CatalogEvaluation, EvaluateCandidatesRequest, Evidence, PlanAnswers, PlanContext, PlanPosition,
    PlanSession, PlanTemplate, RepeatedPrescription, TimedPrescription, TrainingProfile,
)
from backend.tests.publication_helpers import replace_catalog
from backend.tests.test_plan_calculation import inputs
from backend.tests.test_plan_requests import PATH, complete, compose, generate
from backend.training.calculation import calculate_plan
from backend.training.replacement import calculate_replacement, replacement_pool

GOAL = "lower_body_strength"
LIMITATION = "urn:test:knee-injury"
LEGACY_ORDER = ["near", "slightly-long", "slightly-short"]
FEATURES = ["duration_distance", "level_distance", "candidate_minutes", "max_minutes", "is_cardio"]


def model_artifact(*, coef=None):
    return {
        "schema_version": 3,
        "kind": "replacement",
        "model_version": "test-replacement-v3",
        "data_source": "synthetic_v1",
        "trained_at": "2026-12-15T00:00:00Z",
        "data_as_of": "2026-12-14T00:00:00Z",
        "feature_names": FEATURES,
        "impute": [0, 0, 0, 0, 0],
        "mean": [0, 0, 0, 0, 0],
        "scale": [1, 1, 1, 1, 1],
        "coef": coef if coef is not None else [0, 0, 0.1, 0, 1],
        "intercept": 0,
    }


@pytest.fixture
def replacement_case(monkeypatch, tmp_path):
    monkeypatch.setenv("ML_MODEL_DIR", str(tmp_path))
    context = PlanContext(
        client_id=uuid4(), readiness="ready", context_version=uuid4(), revision_id=uuid4(),
        profile_version=uuid4(), profile=TrainingProfile(training_level="beginner"),
        answers=PlanAnswers(
            goal_code=GOAL, sessions_per_week=2, available_weekdays=[2, 5],
            max_session_minutes=44, preferred_session_minutes=30, available_equipment_ids=[],
            limitations_status="declared", limitation_iris=[LIMITATION],
        ),
    )
    evidence = Evidence(
        state="confirmed_for_scope", context_version=context.context_version,
        covered_limitation_iris=[LIMITATION],
    )

    def candidate(iri, minutes, **patch):
        return Candidate(exercise_iri=iri, **({
            "exercise_focus": GOAL, "estimated_position_minutes": minutes,
            "required_equipment_ids": [], "known_contraindication_iris": [],
            "is_catalog_verified": True, "evidence": evidence,
        } | patch))

    catalog = CatalogEvaluation(
        catalog_version="test", source="synthetic", unknown_iris=[], candidates=[
            candidate("original", 12), candidate("slightly-short", 17), candidate("near", 22),
            candidate("slightly-long", 25), candidate("long", 30),
            candidate("contraindicated", 36, known_contraindication_iris=[LIMITATION]),
            candidate("requires-equipment", 35, required_equipment_ids=["rack"]),
            candidate("incomplete", 31, required_equipment_ids=None), candidate("over-limit", 37),
        ],
    )
    original = PlanPosition(
        exercise_iri="original", slot_focus=GOAL, estimated_position_minutes=12,
        prescription=RepeatedPrescription(kind="reps", sets=2, reps=8),
    )
    warmup = original.model_copy(update={"estimated_position_minutes": 5})
    # Pick a position other than the first one in the first session.
    warmup = warmup.model_copy(update={"exercise_iri": "warmup"})
    catalog.candidates.append(candidate("warmup", 5))
    sessions = [
        PlanSession(weekday=day, estimated_total_minutes=20, overhead_minutes=3,
                    positions=[warmup, original])
        for day in (2, 5)
    ]
    return context, sessions, catalog, tmp_path / "replacement.json"


def calculate(case):
    context, sessions, catalog, _ = case
    return calculate_replacement(context, sessions, 1, 1, catalog)


def exercise_order(result):
    return [option.sessions[1].positions[1].exercise_iri for option in result.options]


def test_model_ranks_all_admitted_replacements_before_the_limit(replacement_case, monkeypatch):
    from backend.training import ml_replacement

    *_, path = replacement_case
    path.write_text(json.dumps(model_artifact()))
    real_score = ml_replacement.score_replacement
    scored = []

    def record_score(model, features):
        scored.append(features.candidate_minutes)
        return real_score(model, features)

    monkeypatch.setattr(ml_replacement, "score_replacement", record_score)

    result = calculate(replacement_case)

    assert sorted(scored) == [5, 17, 22, 25, 30]
    assert exercise_order(result) == ["long", "slightly-long", "near"]
    assert all(option.explanation.ranking_source == "ml" for option in result.options)
    assert all(option.explanation.ml_model_version == "test-replacement-v3" for option in result.options)
    assert all(option.explanation.ml_data_source == "synthetic_v1" for option in result.options)
    assert all(option.explanation.ml_data_as_of == datetime(2026, 12, 14, tzinfo=UTC) for option in result.options)
    assert {(entry.exercise_iri, entry.code) for entry in result.diagnostics} == {
        ("contraindicated", "KNOWN_CONTRAINDICATION"),
        ("requires-equipment", "EQUIPMENT_UNAVAILABLE"),
        ("incomplete", "CATALOG_DATA_INCOMPLETE"),
        (None, "SESSION_TIME_LIMIT_EXCEEDED"),
    }


@pytest.mark.parametrize(("goal", "primary_minutes", "initial_iri", "fallback_order", "ml_order"), [
    ("lower_body_strength", [25, 35], "lower-short",
     ["replacement-compact", "replacement-medium", "replacement-extended"],
     ["lower-long", "replacement-extended", "replacement-medium"]),
    ("cardio_endurance", [23], "cardio-steady",
     ["cardio-compact", "cardio-extended"],
     ["cardio-extended", "cardio-compact"]),
])
def test_real_synthetic_replacement_pool_ranks_at_least_two(
    fixtures, monkeypatch, tmp_path, goal, primary_minutes, initial_iri, fallback_order, ml_order,
):
    from backend.catalog import main as catalog_api
    from backend.training import ml_replacement, plan_requests
    from backend.training.calculation import calculate_plan, rank
    from backend.training.templates import load_templates

    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    monkeypatch.setenv("ML_MODEL_DIR", str(tmp_path))
    demo = fixtures["clients"]["demo_client"]
    context = PlanContext(
        client_id=uuid4(), readiness="ready", context_version=uuid4(), revision_id=uuid4(),
        profile_version=uuid4(), profile=TrainingProfile(training_level=demo["expected_training_level"]),
        answers=PlanAnswers.model_validate(demo["answers"] | {"goal_code": goal}),
    )
    monkeypatch.setattr(plan_requests, "fetch_plan_context", lambda _: context)

    def evaluate(exercise_iris, limitation_iris, context_version):
        return catalog_api.evaluate_candidates(EvaluateCandidatesRequest(
            exercise_iris=exercise_iris, limitation_iris=limitation_iris, context_version=context_version,
        ))

    monkeypatch.setattr(plan_requests, "evaluate_candidates", evaluate)
    _, templates, catalog, _ = plan_requests.inputs(context.client_id, load_templates())
    primary = calculate_plan(context, templates, catalog)
    assert [option.sessions[0].estimated_total_minutes for option in primary.options] == primary_minutes
    sessions = primary.options[0].sessions
    pool = replacement_pool(context, templates, sessions[0].positions[0])

    _, _, catalog, _ = plan_requests.inputs(context.client_id, templates, (sessions, 0, 0))
    assert not catalog.unknown_iris
    prefix = "urn:ai-trainer:fixture:exercise:"
    assert {candidate.exercise_iri.removeprefix(prefix) for candidate in catalog.candidates} == (
        {initial_iri} | set(fallback_order) | set(ml_order)
    )
    assert {candidate.exercise_focus for candidate in catalog.candidates} == {goal}

    fallback = calculate_replacement(context, sessions, 0, 0, catalog, candidate_templates=pool)
    (tmp_path / "replacement.json").write_text(json.dumps(model_artifact()))
    real_score = ml_replacement.score_replacement
    scored = []

    def record_score(model, features):
        scored.append(features.is_cardio)
        return real_score(model, features)

    monkeypatch.setattr(ml_replacement, "score_replacement", record_score)
    ranked = calculate_replacement(context, sessions, 0, 0, catalog, candidate_templates=pool)

    def first_session_order(result):
        return [option.sessions[0].positions[0].exercise_iri.removeprefix(prefix) for option in result.options]

    assert fallback.options == sorted(fallback.options, key=rank)
    assert first_session_order(fallback) == fallback_order
    assert all(option.explanation.ranking_source == "fallback" for option in fallback.options)
    assert first_session_order(ranked) == ml_order
    assert all(option.explanation.ranking_source == "ml" for option in ranked.options)
    assert set(scored) == {{"lower_body_strength": 0, "cardio_endurance": 1}[goal]}


def test_replacement_without_current_limitation_evidence_requires_review(replacement_case, fixtures):
    context, sessions, catalog, _ = replacement_case
    candidate = next(entry for entry in catalog.candidates if entry.exercise_iri == "near")
    candidate.evidence = Evidence(state="confirmed_for_scope", profile_scope="none_confirmed",
                                  covered_limitation_iris=[])
    template = PlanTemplate.model_validate(fixtures["templates"]["entries"][0])
    result = calculate_replacement(
        context, sessions, 1, 1, catalog, candidate_templates={"near": template},
    )

    assert result.status == "review_required"
    assert result.options == []
    assert [(entry.exercise_iri, entry.status, entry.code) for entry in result.diagnostics] == [
        ("near", "needs_review", "LIMITATION_EVIDENCE_MISSING"),
    ]


def test_compact_replacement_still_requires_time_for_the_original_timed_prescription(fixtures):
    context, templates, catalog = inputs(fixtures)
    options = calculate_plan(context, templates, catalog).options
    short, long = options
    sessions = [long.sessions[0], short.sessions[1]]
    original = sessions[0].positions[0]
    compact = "urn:ai-trainer:fixture:exercise:replacement-compact"
    catalog.candidates.append(Candidate.model_validate(next(
        candidate for candidate in fixtures["synthetic_catalog"]["entries"]
        if candidate["exercise_iri"] == compact
    )))
    pool = {compact: templates.entries[0]}

    context.answers.max_session_minutes = 25
    result = calculate_replacement(context, sessions, 0, 0, catalog, candidate_templates=pool)

    assert result.status == "no_options"
    assert result.reason_code == "SESSION_TIME_LIMIT_EXCEEDED"

    context.answers.max_session_minutes = 35
    result = calculate_replacement(context, sessions, 0, 0, catalog, candidate_templates=pool)

    (option,) = result.options
    assert option.sessions[0].estimated_total_minutes == 35
    assert option.sessions[0].positions[0].estimated_position_minutes == 31
    assert option.sessions[0].positions[0].prescription == original.prescription
    assert option.replacement_candidate_minutes == 19


def test_model_uses_legacy_order_for_score_ties(replacement_case):
    *_, path = replacement_case
    path.write_text(json.dumps(model_artifact(coef=[0, 0, 0, 0, 0])))

    result = calculate(replacement_case)

    assert exercise_order(result) == LEGACY_ORDER
    assert all(option.explanation.ranking_source == "ml" for option in result.options)


@pytest.mark.parametrize("problem", ["missing", "corrupt", "wrong-features", "legacy-4-features", "legacy-5-features"])
def test_unavailable_model_keeps_the_legacy_order(replacement_case, caplog, problem):
    context, _, _, path = replacement_case
    if problem == "corrupt":
        path.write_text("{")
    elif problem == "wrong-features":
        path.write_text(json.dumps(model_artifact() | {"feature_names": FEATURES[::-1]}))
    elif problem.startswith("legacy"):
        artifact = model_artifact() | {"schema_version": 1, "model_version": "replacement-synthetic-v1"}
        if problem == "legacy-4-features":
            for name in ("feature_names", "impute", "mean", "scale", "coef"):
                artifact[name] = artifact[name][:-1]
        path.write_text(json.dumps(artifact))

    result = calculate(replacement_case)

    assert exercise_order(result) == LEGACY_ORDER
    assert all(option.explanation.ranking_source == "fallback" for option in result.options)
    assert "model_unavailable" in caplog.text
    assert str(context.client_id) not in caplog.text
    assert str(path) not in caplog.text


@pytest.mark.parametrize("problem", ["exception", "nan", "non-numeric"])
def test_score_failure_discards_all_scores(replacement_case, monkeypatch, caplog, problem):
    from backend.training import ml_replacement

    *_, path = replacement_case
    path.write_text(json.dumps(model_artifact()))
    real_score = ml_replacement.score_replacement

    def score_with_failure(model, features):
        # This option comes after a valid scored option in candidate order.
        if features.candidate_minutes == 22:
            if problem == "exception":
                raise RuntimeError("Private client data")
            return float("nan") if problem == "nan" else "unknown"
        return real_score(model, features)

    monkeypatch.setattr(ml_replacement, "score_replacement", score_with_failure)
    result = calculate(replacement_case)

    assert exercise_order(result) == LEGACY_ORDER
    assert all(option.explanation.ranking_source == "fallback" for option in result.options)
    assert ("RuntimeError" if problem == "exception" else "ValueError") in caplog.text
    assert "Private client data" not in caplog.text


def test_model_ranking_is_saved_and_publication_rechecks_catalog(signed_in, fixtures):
    complete(signed_in, fixtures)
    baseline = generate(signed_in).json()
    script = """
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from starlette.testclient import TestClient
from backend.training.clients import check_session
from backend.training.db import Session
from backend.training.main import app
from backend.training.models import PlanRequest

requests = "/api/v1/plans/requests"
with Session() as db:
    actor = db.get(PlanRequest, UUID(sys.argv[1])).client_id
app.dependency_overrides[check_session] = lambda: actor

def post(client, route, key, payload, expected_status=201):
    response = client.post(route, json=payload, headers={"Idempotency-Key": key})
    assert response.status_code == expected_status, response.text
    return response.json()

with TemporaryDirectory() as directory, TestClient(app) as client:
    os.environ["ML_MODEL_DIR"] = directory
    artifact = Path(directory) / "replacement.json"
    artifact.write_text(sys.argv[2])
    primary = post(client, requests, "primary-with-model", {"mode": "new_plan"})
    assert [option["sessions"][0]["estimated_total_minutes"] for option in primary["options"]] == [25, 35]
    assert all(option["explanation"]["ranking_source"] == "dss" for option in primary["options"])
    assert all("ml_model_version" not in option["explanation"] for option in primary["options"])

    post(client, f"{requests}/{primary['request_id']}/confirm", "publish-primary", {
        "option_id": primary["options"][0]["option_id"],
    })
    current = client.get("/api/v1/plans/current").json()["current"]
    payload = {
        "mode": "replace_item", "base_plan_version_id": current["plan_version_id"],
        "item_id": current["sessions"][0]["positions"][0]["item_id"],
    }
    draft = post(client, requests, "ml-replacement", payload)
    assert draft["options"][0]["explanation"]["ranking_source"] == "ml"
    assert draft["options"][0]["explanation"]["ml_model_version"] == "test-replacement-v3"
    assert draft["options"][0]["explanation"]["ml_data_source"] == "synthetic_v1"
    assert draft["options"][0]["explanation"]["ml_data_as_of"] == "2026-12-14T00:00:00Z"
    assert "replacement_candidate_minutes" not in draft["options"][0]
    artifact.write_text("{")
    assert post(client, requests, "ml-replacement", payload, 200) == draft
    assert client.get(f"{requests}/{draft['request_id']}").json() == draft
    fresh = post(client, requests, "new-after-model-failure", payload)
    assert fresh["options"][0]["explanation"]["ranking_source"] == "fallback"
    assert "ml_model_version" not in fresh["options"][0]["explanation"]
    print(json.dumps(draft))
"""
    draft = json.loads(compose(
        "exec", "-T", "training", "python", "-c", script,
        baseline["request_id"], json.dumps(model_artifact()),
    ).stdout)
    ranked = draft["options"][0]
    replacement_iri = ranked["sessions"][0]["positions"][0]["exercise_iri"]
    changed = deepcopy(fixtures)
    for candidate in changed["synthetic_catalog"]["entries"]:
        if candidate["exercise_iri"] == replacement_iri:
            candidate["required_equipment_ids"] = ["rack"]
            break
    try:
        replace_catalog(changed)
        response = signed_in.post(
            f"{PATH}/{draft['request_id']}/confirm",
            headers={"Idempotency-Key": "reject-ml-replacement"},
            json={"option_id": ranked["option_id"], "base_plan_version_id": draft["base_plan_version_id"]},
        )
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "OPTION_NOT_ELIGIBLE"
        current = signed_in.get("/api/v1/plans/current").json()["current"]
        assert current["plan_version_id"] == draft["base_plan_version_id"]
    finally:
        replace_catalog(fixtures)


def test_incompatible_replacement_v2_uses_fallback(replacement_case):
    *_, path = replacement_case
    path.write_text(json.dumps(model_artifact() | {"schema_version": 2, "model_version": "test-replacement-v2"}))

    result = calculate(replacement_case)

    assert exercise_order(result) == LEGACY_ORDER
    assert all(option.explanation.ranking_source == "fallback" for option in result.options)


@pytest.mark.parametrize("kind,preferred,distance", [
    ("timed", 30, 16), ("reps", 30, 2), ("reps", None, 0),
])
def test_effective_distance_respects_rest_and_missing_preference(replacement_case, fixtures, kind, preferred, distance):
    context, sessions, catalog, _ = replacement_case
    context.answers.preferred_session_minutes = preferred
    for session in sessions:
        slot = session.positions[1]
        if kind == "timed":
            slot.prescription = TimedPrescription(kind="timed", sets=2, duration_seconds=300, rest_seconds=1200)
        else:
            slot.prescription = RepeatedPrescription(kind="reps", sets=2, reps=8, rest_seconds=1200)
    template = PlanTemplate.model_validate(fixtures["templates"]["entries"][0])
    result = calculate_replacement(context, sessions, 1, 1, catalog, candidate_templates={"near": template})
    (option,) = result.options
    from backend.ml.contracts import replacement_features

    features = replacement_features(context, option)

    assert features.duration_distance == distance
    assert features.candidate_minutes == 22
