from collections import defaultdict
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from random import Random
from uuid import uuid4

import pytest

from backend.clock import club_tz
from backend.ml.contracts import HistoryFeatures, ReplacementFeatures, history_features, window_start
from backend.ml.synthetic import absence_label, make_dataset

END = datetime(2026, 12, 15, 11, tzinfo=UTC)
DAY = timedelta(days=1)


def test_deterministic_data_and_separate_populations():
    first = make_dataset(42, 8, END)
    assert first == make_dataset(42, 8, END)
    validation = make_dataset(43, 8, END, namespace="validation")
    demo = make_dataset(42, 8, END, namespace="demo")
    assert len({client.client_id for dataset in (first, validation, demo) for client in dataset.clients}) == 24
    for other in (validation, demo):
        assert [v.visited_at for v in first.clients[0].visits] != [v.visited_at for v in other.clients[0].visits]


def test_demo_visits_use_distinct_local_dates(monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Asia/Novosibirsk")
    clients = make_dataset(20261215, 100, datetime(2026, 12, 17, tzinfo=UTC), namespace="demo").clients
    for client in clients:
        dates = [visit.visited_at.astimezone(club_tz()).date() for visit in client.visits]
        assert len(dates) == len(set(dates))


def test_demo_population_diversity(monkeypatch, fixtures):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    from backend.clients import questionnaire

    monkeypatch.setattr(questionnaire, "references", lambda: fixtures["synthetic_catalog"]["form_references"])
    as_of = datetime(2026, 12, 18, tzinfo=UTC)
    data = make_dataset(20261215, 100, as_of, namespace="demo")
    assert data.generator_version == "synthetic-generator-2"
    clients = data.clients
    assert len(clients) == len({client.client_id for client in clients}) == 100
    assert len({c.answers.experience_level for c in clients}) == 3
    assert {c.answers.sessions_per_week for c in clients} == {1, 2, 3}
    assert len({tuple(c.answers.available_weekdays) for c in clients}) >= 3
    assert {e for c in clients for e in c.answers.available_equipment_ids} == {"synthetic_mat", "synthetic_band"}
    assert any(not c.answers.available_equipment_ids for c in clients)
    assert len({tuple(c.answers.limitation_iris) for c in clients}) >= 3
    assert len({len(c.visits) for c in clients}) >= 3
    assert any(w.rpe is None for c in clients for w in c.workouts)
    assert len({c.answers.preferred_session_minutes for c in clients}) > 1
    assert len({c.answers.limitations_status for c in clients}) == 2
    assert len({c.plan.template_key for c in clients}) > 1
    assert len({w.rpe for c in clients for w in c.workouts}) > 3
    assert {client.answers.goal_code for client in clients} == {"lower_body_strength", "cardio_endurance"}
    from backend.plan_contract import CatalogEvaluation, PlanContext, TemplateCatalog
    from backend.training.validation import validate_saved_plan

    source = fixtures["synthetic_catalog"]
    exercises = {entry["exercise_iri"]: entry for entry in source["entries"]}
    catalog = CatalogEvaluation(catalog_version=source["catalog_version"], source=source["source"],
                                candidates=list(exercises.values()), unknown_iris=[])
    templates = {t.template_key: t for t in TemplateCatalog.model_validate(fixtures["templates"]).entries}
    for client in clients:
        answers = client.answers
        questionnaire.validate_answers(answers.model_dump(), complete=True)
        template = templates[client.plan.template_key]
        assert (template.goal_code, template.sessions_per_week) == (answers.goal_code, answers.sessions_per_week)
        context = PlanContext(client_id=client.client_id, readiness="ready", context_version=uuid4(),
                              revision_id=uuid4(), profile_version=uuid4(), answers=answers,
                              profile={"training_level": answers.experience_level})
        validation = validate_saved_plan(context, client.plan.sessions, catalog)
        assert validation.result == ("passed" if not answers.limitation_iris else "not_eligible")
        assert client.visits and client.workouts
        assert len(client.plan.sessions) == answers.sessions_per_week
        days = {s.weekday for s in client.plan.sessions}
        assert days <= set(answers.available_weekdays)
        assert all(s.estimated_total_minutes <= answers.max_session_minutes for s in client.plan.sessions)
        assert all(p.slot_focus == answers.goal_code for s in client.plan.sessions for p in s.positions)
        assert all(set(exercises[p.exercise_iri]["required_equipment_ids"]) <= set(answers.available_equipment_ids)
                   for session in client.plan.sessions for p in session.positions)
        assert all(
            exercises[p.exercise_iri]["exercise_focus"] == answers.goal_code
            for session in client.plan.sessions for p in session.positions
        )
        visits = [v.visited_at for v in client.visits]
        assert visits == sorted(set(visits)) and visits[-1] <= as_of
        for workout in client.workouts:
            assert workout.weekday in days
            assert workout.started_at.astimezone(club_tz()).isoweekday() == workout.weekday
            assert workout.started_at <= as_of
            assert any(visit <= workout.started_at < visit + timedelta(hours=1) for visit in visits)


def test_history_excludes_future_and_old_events_and_preserves_missing_values(monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Asia/Novosibirsk")
    visits = [END - 90 * DAY, END - 30 * DAY, END + DAY]
    assert history_features(visits, [], END) is None
    visits.append(END - DAY)
    workouts = [
        SimpleNamespace(started_at=END, rpe=None, high_fatigue=None),
        SimpleNamespace(started_at=END + DAY, rpe=9, high_fatigue=True),
        SimpleNamespace(started_at=END - 30 * DAY, rpe=4, high_fatigue=False),
    ]
    assert history_features(visits, workouts, END) == HistoryFeatures(
        visits_30d=1, days_since_visit=1, workouts_30d=1,
        mean_rpe_30d=None, high_fatigue_fraction_30d=None,
    )


def test_local_calendar_window_accounts_for_dst(monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Europe/Berlin")
    end = datetime(2026, 4, 1, 0, tzinfo=UTC)
    assert window_start(end, 30) == datetime(2026, 3, 2, 1, tzinfo=UTC)
    history = history_features([end - 3 * DAY, end - timedelta(hours=3)], [], end)
    assert history.days_since_visit == 1


def test_absence_requires_full_horizon_and_counts_only_subsequent_visits():
    assert absence_label([], END, END + 29 * DAY) is None
    assert absence_label([END, END + 31 * DAY], END, END + 30 * DAY) == 1
    assert absence_label([END + 30 * DAY], END, END + 30 * DAY) == 0


def test_observations_have_both_classes_and_labels_match_actual_events():
    data = make_dataset(42, 50, END)
    assert data.data_source == "synthetic_v1"
    assert {row.label for row in data.history} == {0, 1}
    assert len({row.as_of for row in data.history}) >= 2
    clients = {c.client_id: c for c in data.clients}
    for row in data.history:
        horizon = row.as_of + 30 * DAY
        assert horizon <= END
        visits = [v.visited_at for v in clients[row.client_id].visits]
        assert row.features == history_features(visits, clients[row.client_id].workouts, row.as_of)
        assert row.features.visits_30d == sum(row.as_of - 30 * DAY < v <= row.as_of for v in visits)
        assert row.label == int(not any(row.as_of < v <= horizon for v in visits))

    groups = defaultdict(list)
    assert {row.label for row in data.replacements} == {0, 1}
    assert {row.features.is_cardio for row in data.replacements} == {0, 1}
    assert {row.as_of for row in data.replacements} == {END - i * DAY for i in (90, 60, 30)}
    for row in data.replacements:
        client = clients[row.client_id]
        assert client.answers.limitations_status == "none_confirmed"
        assert row.features.is_cardio == {"lower_body_strength": 0, "cardio_endurance": 1}[client.answers.goal_code]
        assert row.as_of <= END
        assert row.features.candidate_minutes + client.plan.sessions[0].overhead_minutes <= row.features.max_minutes
        assert row.baseline_rank[:2] == (row.features.duration_distance, row.features.level_distance)
        groups[row.request_id].append(row)
    for rows in groups.values():
        assert len({row.client_id for row in rows}) == 1
        assert len({row.as_of for row in rows}) == 1
        assert len(rows) >= 2


def test_invalid_features_and_naive_time_are_rejected():
    with pytest.raises(ValueError):
        make_dataset(42, 1, END.replace(tzinfo=None))
    with pytest.raises(ValueError):
        HistoryFeatures(visits_30d=-1, days_since_visit=0, workouts_30d=1,
                        mean_rpe_30d=11, high_fatigue_fraction_30d=2)
    with pytest.raises(ValueError):
        ReplacementFeatures(duration_distance=float("nan"), level_distance=1, candidate_minutes=20, max_minutes=30)


@pytest.mark.parametrize("value", [-1, 2, True, "1"])
def test_replacement_features_reject_non_binary_cardio(value):
    with pytest.raises(ValueError):
        ReplacementFeatures(duration_distance=0, level_distance=1, candidate_minutes=20, max_minutes=30,
                            is_cardio=value)


def test_synthetic_recent_history_adds_second_distinct_visit_without_fake_workout(monkeypatch):
    from backend.ml.synthetic import SyntheticVisit, _ensure_recent_visits

    monkeypatch.setenv('CLUB_TIMEZONE', 'Europe/Berlin')
    end = datetime(2026, 4, 1, tzinfo=UTC)
    tz = club_tz()
    visits = [SyntheticVisit(id=uuid4(), visited_at=end - DAY)]
    workouts = []
    _ensure_recent_visits(uuid4(), [1, 3], end.astimezone(tz).date(), end, visits, workouts, Random(42), tz)
    recent = [v for v in visits if window_start(end, 80) < v.visited_at <= end]
    assert len({v.visited_at for v in recent}) >= 2
    assert len({v.id for v in visits}) == len(visits)
    assert workouts == []


def test_synthetic_recent_visit_avoids_existing_local_date(monkeypatch):
    from backend.ml.synthetic import SyntheticVisit, _ensure_recent_visits

    monkeypatch.setenv("CLUB_TIMEZONE", "Europe/Berlin")
    end = datetime(2026, 4, 1, tzinfo=UTC)
    tz = club_tz()
    day = end.astimezone(tz).date() - timedelta(days=80)
    existing = datetime.combine(day, datetime.min.time().replace(hour=12), tz).astimezone(UTC)
    visits = [SyntheticVisit(id=uuid4(), visited_at=existing)]
    _ensure_recent_visits(uuid4(), [day.isoweekday()], end.astimezone(tz).date(), end, visits, [], Random(42), tz)
    dates = [visit.visited_at.astimezone(tz).date() for visit in visits]
    assert len(dates) == len(set(dates)) == 2


def test_synthetic_boundary_visit_is_not_counted_as_recent(monkeypatch):
    from backend.ml.synthetic import SyntheticVisit, _ensure_recent_visits

    monkeypatch.setenv('CLUB_TIMEZONE', 'Europe/Berlin')
    end = datetime(2026, 4, 1, tzinfo=UTC)
    tz = club_tz()
    visits = [SyntheticVisit(id=uuid4(), visited_at=window_start(end, 80))]
    _ensure_recent_visits(uuid4(), [2, 4], end.astimezone(tz).date(), end, visits, [], Random(3), tz)
    assert len({v.visited_at for v in visits if window_start(end, 80) < v.visited_at <= end}) >= 2


def test_new_demo_population_has_sufficient_history_without_hiding_empty_case():
    data = make_dataset(20261215, 100, END, namespace='demo')
    assert all(history_features([v.visited_at for v in c.visits], c.workouts, END) is not None for c in data.clients)
    assert history_features([], [], END) is None


def test_synthetic_replacement_features_match_runtime(fixtures, monkeypatch, tmp_path):
    from backend.plan_contract import Candidate, CatalogEvaluation, PlanContext, TemplateCatalog
    from backend.training.calculation import LEVELS, rank
    from backend.training.replacement import calculate_replacement, replacement_pool

    monkeypatch.setenv("ML_MODEL_DIR", str(tmp_path))
    dataset = make_dataset(20261215, 100, datetime(2026, 12, 18, tzinfo=UTC), namespace="demo")
    templates = TemplateCatalog.model_validate(fixtures["templates"])
    source = fixtures["synthetic_catalog"]
    catalog = CatalogEvaluation(
        catalog_version=source["catalog_version"], source=source["source"],
        candidates=[Candidate.model_validate(entry) for entry in source["entries"]], unknown_iris=[],
    )
    expected = {}
    for client in dataset.clients:
        context = PlanContext(
            client_id=client.client_id, readiness="ready", context_version=uuid4(), revision_id=uuid4(),
            profile_version=uuid4(), answers=client.answers, profile={"training_level": client.answers.experience_level},
        )
        sessions = client.plan.sessions
        pool = replacement_pool(context, templates, sessions[0].positions[0])
        for iri, template in pool.items():
            result = calculate_replacement(context, sessions, 0, 0, catalog, candidate_templates={iri: template})
            for option in result.options:
                distance = sum(abs(session.estimated_total_minutes - client.answers.preferred_session_minutes)
                               for session in option.sessions)
                level_distance = abs(LEVELS.index(template.template_level) - LEVELS.index(client.answers.experience_level))
                features = ReplacementFeatures(
                    duration_distance=distance, level_distance=level_distance,
                    candidate_minutes=next(c.estimated_position_minutes for c in catalog.candidates if c.exercise_iri == iri),
                    max_minutes=client.answers.max_session_minutes, is_cardio=int(client.answers.goal_code == "cardio_endurance"),
                )
                expected[client.client_id, rank(option)[3]] = (features, int(distance + 8 * level_distance <= 18), rank(option))

    actual = {(row.client_id, row.baseline_rank[3]): (row.features, row.label, row.baseline_rank)
              for row in dataset.replacements}
    assert len(actual) == len(dataset.replacements) > 0
    mismatches = sum(actual.get(key) != expected.get(key) for key in actual.keys() | expected.keys())
    label_mismatches = sum(actual[key][1] != expected[key][1] for key in actual.keys() & expected.keys())
    assert mismatches == 0
    assert label_mismatches == 0
