"""Reproducible, offline examples for the demo. No application database is read."""
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, time, timedelta
from random import Random
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import AwareDatetime, BaseModel, Field

from backend.catalog.main import demo_data
from backend.clock import club_tz
from backend.ml.contracts import DATA_SOURCE, HistoryFeatures, ReplacementFeatures, history_features, window_start
from backend.plan_contract import (
    Candidate, CatalogEvaluation, Day, Explanation, Level, PlanAnswers, PlanContext,
    PlanOption, PlanPosition, PlanTemplate, TemplateCatalog, TrainingProfile,
)
from backend.training.calculation import LEVELS, option_for, rank
from backend.training.validation import validate_saved_plan

DAY = timedelta(days=1)
SNAPSHOT_DAYS = (90, 60, 30)


class SyntheticAnswers(PlanAnswers):
    experience_level: Level


class SyntheticVisit(BaseModel):
    id: UUID
    visited_at: AwareDatetime


class SyntheticWorkout(BaseModel):
    id: UUID
    started_at: AwareDatetime
    weekday: Day
    rpe: int | None = Field(ge=0, le=10)
    high_fatigue: bool | None


class SyntheticClient(BaseModel):
    client_id: UUID
    answers: SyntheticAnswers
    plan: PlanOption
    visits: list[SyntheticVisit]
    workouts: list[SyntheticWorkout]


class HistoryObservation(BaseModel):
    client_id: UUID
    as_of: AwareDatetime
    features: HistoryFeatures
    label: Literal[0, 1]


class ReplacementObservation(BaseModel):
    client_id: UUID
    as_of: AwareDatetime
    request_id: UUID
    features: ReplacementFeatures
    label: Literal[0, 1]
    baseline_rank: tuple[int, int, str, tuple[str, ...]]


class SyntheticDataset(BaseModel):
    data_source: Literal["synthetic_v1"] = DATA_SOURCE
    as_of: AwareDatetime
    clients: list[SyntheticClient]
    history: list[HistoryObservation]
    replacements: list[ReplacementObservation]


def absence_label(visits: Iterable[datetime], as_of: datetime, observed_until: datetime) -> int | None:
    horizon = as_of + 30 * DAY
    if horizon > observed_until:
        return None
    return int(not any(as_of < visit <= horizon for visit in visits))


def _history(client: SyntheticClient, observed_until: datetime) -> Iterator[HistoryObservation]:
    visits = [v.visited_at for v in client.visits]
    for days in SNAPSHOT_DAYS:
        as_of = observed_until - days * DAY
        features = history_features(visits, client.workouts, as_of)
        label = absence_label(visits, as_of, observed_until)
        if features is not None and label is not None:
            yield HistoryObservation(client_id=client.client_id, as_of=as_of, features=features, label=label)


def _ensure_recent_visits(client_id: UUID, weekdays: list[int], today, end, visits: list[SyntheticVisit], workouts: list[SyntheticWorkout], rng: Random, tz) -> None:
    """Ensure two visits inside the last 80 local-calendar days, without inventing workouts."""
    lower_bound = window_start(end, 80)
    existing_times = {v.visited_at for v in visits}
    existing_dates = {stamp.astimezone(tz).date() for stamp in existing_times}
    existing_ids = {v.id for v in visits}
    recent = {stamp.astimezone(tz).date() for stamp in existing_times if lower_bound < stamp <= end}
    for offset in range(80, -1, -1):
        if len(recent) >= 2:
            break
        target_date = today - timedelta(days=offset)
        if target_date.isoweekday() not in weekdays or target_date in existing_dates:
            continue
        stamp = datetime.combine(target_date, time(rng.randint(8, 20)), tz).astimezone(UTC)
        visit_id = uuid5(client_id, f"recent_visit/{offset}")
        if not lower_bound < stamp <= end or stamp in existing_times or visit_id in existing_ids:
            continue
        visits.append(SyntheticVisit(id=visit_id, visited_at=stamp))
        recent.add(target_date)
        existing_times.add(stamp)
        existing_dates.add(target_date)
        existing_ids.add(visit_id)
    if len(recent) < 2:
        raise ValueError("Cannot build two recent visits for the supplied schedule")


def _events(client_id: UUID, weekdays: list[int], end: datetime):
    rng = Random(uuid5(client_id, "events").int)
    tz = club_tz()
    today = end.astimezone(tz).date()
    frequency = rng.choice((0.2, 0.5, 0.9))
    # Раньше посещаемость могла прекращаться, но не раньше чем за 90 дней до today.
    stop = rng.randint(10, 65) if rng.random() < 0.35 else 0
    visits, workouts = [], []
    for days in range(179, 0, -1):
        date = today - days * DAY
        if date.isoweekday() not in weekdays:
            continue
        # Не обрываем посещаемость в последние 90 дней (минимум 3 месяца).
        if stop and days <= stop and days > 90:
            continue
        probability = frequency * (min(1, (days - stop) / 45) if stop else 1)
        if visits and rng.random() > probability:
            continue
        stamp = datetime.combine(date, time(rng.randint(8, 20)), tz).astimezone(UTC)
        if stamp > end:
            continue
        visits.append(SyntheticVisit(id=uuid5(client_id, f"visit/{days}"), visited_at=stamp))
        if workouts and rng.random() < 0.2:
            continue
        effort = rng.randint(3, 10)
        workouts.append(SyntheticWorkout(
            id=uuid5(client_id, f"workout/{days}"), started_at=stamp + timedelta(minutes=10),
            weekday=date.isoweekday(), rpe=effort if rng.random() > 0.15 else None,
            high_fatigue=effort >= 8 if rng.random() > 0.15 else None,
        ))
    _ensure_recent_visits(client_id, weekdays, today, end, visits, workouts, rng, tz)
    # Убираем возможные дубликаты и сортируем по времени.
    unique: dict[datetime, SyntheticVisit] = {}
    for v in visits:
        if v.visited_at not in unique or v.id < unique[v.visited_at].id:
            unique[v.visited_at] = v
    visits = [unique[dt] for dt in sorted(unique)]
    return visits, workouts


def _client(
    client_id: UUID, as_of: datetime, template: PlanTemplate, exercise: Candidate, limitations: list[str],
) -> tuple[SyntheticClient, PlanContext]:
    rng = Random(client_id.int)
    weekdays = sorted(rng.sample(range(1, 8), template.sessions_per_week))
    answers = SyntheticAnswers(
        goal_code=template.goal_code, experience_level=rng.choice(LEVELS),
        sessions_per_week=template.sessions_per_week, available_weekdays=weekdays,
        preferred_session_minutes=rng.choice((20, 25, 30, 35)), max_session_minutes=rng.choice((35, 40, 45, 50)),
        available_equipment_ids=[], limitations_status="declared" if limitations else "none_confirmed",
        limitation_iris=limitations,
    )
    context = PlanContext(
        client_id=client_id, readiness="ready", answers=answers, profile=TrainingProfile(training_level=answers.experience_level),
        context_version=uuid5(client_id, "context"), revision_id=uuid5(client_id, "revision"),
        profile_version=uuid5(client_id, "profile"),
    )
    slot = template.session_template.slots[0]
    position = PlanPosition(
        exercise_iri=exercise.exercise_iri, display_name=exercise.display_name,
        slot_focus=slot.slot_focus, estimated_position_minutes=exercise.estimated_position_minutes,
        prescription=slot.prescription,
    )
    # A historical snapshot is not a clearance. Declared limitations still need review.
    total = template.session_template.overhead_minutes + position.estimated_position_minutes
    plan = option_for(context, template, [position], total)
    visits, workouts = _events(client_id, weekdays, as_of)
    return SyntheticClient(
        client_id=client_id, answers=answers, plan=plan, visits=visits, workouts=workouts,
    ), context


def _replacements(
    client: SyntheticClient, context: PlanContext, exercise: Candidate, as_of: datetime,
) -> Iterator[ReplacementObservation]:
    """Vary the first exercise in the first session; keep every other session unchanged."""
    request_id = uuid5(client.client_id, "replacement")
    rng = Random(request_id.int)
    session, *rest = client.plan.sessions
    preferred = client.answers.preferred_session_minutes
    for minutes in (10, 14, 18, 22, 26, 30, 34, 38, 42, 46, 50):
        iri = f"urn:synthetic:replacement:{minutes}"
        candidate = exercise.model_copy(update={"exercise_iri": iri, "estimated_position_minutes": minutes})
        catalog = CatalogEvaluation(
            catalog_version=DATA_SOURCE, source="synthetic", candidates=[candidate, exercise], unknown_iris=[],
        )
        position = session.positions[0].model_copy(update={
            "exercise_iri": iri, "estimated_position_minutes": minutes,
        })
        changed = session.model_copy(update={
            "positions": [position], "estimated_total_minutes": session.overhead_minutes + minutes,
        })
        sessions = [changed, *rest]
        if validate_saved_plan(context, sessions, catalog).result != "passed":
            continue
        level = rng.choice(LEVELS)
        distance = sum(abs(s.estimated_total_minutes - preferred) for s in sessions)
        level_distance = abs(LEVELS.index(level) - LEVELS.index(client.answers.experience_level))
        option = PlanOption(
            template_key="replacement", template_level=level, sessions=sessions,
            explanation=Explanation(
                preferred_session_minutes=preferred, total_preference_distance=distance,
                template_level_distance=level_distance,
            ),
        )
        features = ReplacementFeatures(
            duration_distance=distance, level_distance=level_distance, candidate_minutes=minutes,
            max_minutes=client.answers.max_session_minutes, is_cardio=int(context.answers.goal_code == "cardio_endurance"),
        )
        # Artificial preference, independent of eligibility checks and reviewer decisions.
        label = int(distance + 8 * level_distance <= 18)
        yield ReplacementObservation(
            client_id=client.client_id, as_of=as_of, request_id=request_id, features=features,
            label=label, baseline_rank=rank(option),
        )


def make_dataset(seed: int, n_clients: int, as_of: datetime, *, namespace: str = "training") -> SyntheticDataset:
    if as_of.utcoffset() is None or n_clients < 1:
        raise ValueError("Expected timezone-aware as_of and a positive client count")
    as_of = as_of.astimezone(UTC)
    population = uuid5(NAMESPACE_URL, f"sportclubai/{DATA_SOURCE}/{namespace}/{seed}")
    fixtures = demo_data()
    templates = TemplateCatalog.model_validate(fixtures["templates"])
    catalog = fixtures["synthetic_catalog"]
    exercises = {row["exercise_iri"]: Candidate.model_validate(row) for row in catalog["entries"]}
    clients, history, replacements = [], [], []
    for index in range(n_clients):
        client_id = uuid5(population, str(index))
        rng = Random(uuid5(client_id, "plan").int)
        template = rng.choice(templates.entries)
        exercise = exercises[template.session_template.slots[0].exercise_pool_iris[0]]
        limitations = catalog["form_references"]["limitation_iris"] if rng.random() < 0.25 else []
        client, context = _client(client_id, as_of, template, exercise, limitations)
        clients.append(client)
        history.extend(_history(client, as_of))
        request_time = as_of - rng.choice(SNAPSHOT_DAYS) * DAY
        replacements.extend(_replacements(client, context, exercise, request_time))
    return SyntheticDataset(as_of=as_of, clients=clients, history=history, replacements=replacements)
