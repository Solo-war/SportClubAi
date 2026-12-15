from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session

from backend.clock import calendar_days, ensure_utc
from backend.ml.contracts import HistoryFeatures, window_start
from backend.training.timestamps import Rfc3339Datetime
from backend.training.visit_models import Visit
from backend.training.workout_models import WorkoutSession


MAX_HISTORY_BATCH = 100


class HistoryFeaturesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_ids: list[UUID] = Field(max_length=MAX_HISTORY_BATCH)
    as_of: Rfc3339Datetime


class HistoryFeatureItem(BaseModel):
    client_id: UUID
    status: Literal["ready", "insufficient_history"]
    features: HistoryFeatures | None


class HistoryFeaturesResponse(BaseModel):
    as_of: datetime
    items: list[HistoryFeatureItem]


def get_history_features(db: Session, client_ids: list[UUID], as_of: datetime) -> list[HistoryFeatureItem]:
    if len(client_ids) > MAX_HISTORY_BATCH:
        raise ValueError(f"client_ids must contain at most {MAX_HISTORY_BATCH} entries")
    if as_of.utcoffset() is None:
        raise ValueError("as_of must include a timezone offset")
    if not client_ids:
        return []

    as_of = ensure_utc(as_of)
    start_30d = window_start(as_of, 30)
    start_90d = window_start(as_of, 90)
    visits = (
        select(
            Visit.client_id,
            func.count().filter(Visit.visited_at > start_30d).label("visit_count"),
            func.max(Visit.visited_at).label("last_visit"),
        )
        .where(
            Visit.client_id.in_(client_ids),
            Visit.visited_at > start_90d,
            Visit.visited_at <= as_of,
            Visit.recorded_at <= as_of,
        )
        .group_by(Visit.client_id)
        .having(func.count() >= 2)
        .subquery()
    )
    workouts = (
        select(
            WorkoutSession.client_id,
            func.count().label("workout_count"),
            func.avg(WorkoutSession.rpe).label("mean_rpe"),
            func.avg(cast(WorkoutSession.high_fatigue, Integer)).label("high_fatigue_fraction"),
        )
        .where(
            WorkoutSession.client_id.in_(client_ids),
            WorkoutSession.started_at > start_30d,
            WorkoutSession.started_at <= as_of,
            WorkoutSession.recorded_at <= as_of,
        )
        .group_by(WorkoutSession.client_id)
        .subquery()
    )

    # Both aggregates use the same database snapshot, including during concurrent writes.
    rows = db.execute(
        select(
            visits.c.client_id, visits.c.visit_count, visits.c.last_visit,
            workouts.c.workout_count, workouts.c.mean_rpe, workouts.c.high_fatigue_fraction,
        ).select_from(visits.outerjoin(workouts, visits.c.client_id == workouts.c.client_id))
    )
    features_by_client = {
        row.client_id: HistoryFeatures(
            visits_30d=row.visit_count,
            days_since_visit=calendar_days(row.last_visit, as_of),
            workouts_30d=row.workout_count or 0,
            mean_rpe_30d=row.mean_rpe,
            high_fatigue_fraction_30d=row.high_fatigue_fraction,
        )
        for row in rows
    }
    items = []
    for client_id in client_ids:
        features = features_by_client.get(client_id)
        items.append(HistoryFeatureItem(
            client_id=client_id,
            status="ready" if features is not None else "insufficient_history",
            features=features,
        ))
    return items
