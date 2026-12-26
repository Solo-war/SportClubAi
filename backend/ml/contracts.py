"""Input contracts shared by offline training and serving."""
import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from backend.clock import calendar_days, club_tz
from backend.plan_contract import PlanContext, PlanOption

DATA_SOURCE = "synthetic_v1"
REPLACEMENT_SCHEMA_VERSION = 3
MODEL_KINDS = ("behavior", "risk", "replacement")
HISTORY_FEATURE_NAMES = (
    "visits_30d", "days_since_visit", "workouts_30d", "mean_rpe_30d", "high_fatigue_fraction_30d",
    "mean_rpe_30d_missing", "high_fatigue_fraction_30d_missing",
)


class HistoryFeatures(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    visits_30d: int = Field(ge=0)
    days_since_visit: int = Field(ge=0)
    workouts_30d: int = Field(ge=0)
    mean_rpe_30d: float | None = Field(ge=0, le=10)
    high_fatigue_fraction_30d: float | None = Field(ge=0, le=1)


class ReplacementFeatures(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    duration_distance: float = Field(ge=0)
    level_distance: int = Field(ge=0, le=2)
    candidate_minutes: int = Field(gt=0)
    max_minutes: int = Field(gt=0)
    is_cardio: int = Field(default=0, ge=0, le=1)


def model_version(artifact: dict) -> str:
    content = {key: value for key, value in artifact.items() if key not in {"trained_at", "model_version"}}
    digest = hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return f"{artifact['kind']}-synthetic-{digest[:16]}"


def replacement_features(context: PlanContext, option: PlanOption) -> ReplacementFeatures:
    preferred = context.answers.preferred_session_minutes
    return ReplacementFeatures(
        duration_distance=0 if preferred is None else sum(
            abs(session.estimated_total_minutes - preferred) for session in option.sessions
        ),
        level_distance=option.explanation.template_level_distance,
        candidate_minutes=option.replacement_candidate_minutes,
        max_minutes=context.answers.max_session_minutes,
        is_cardio=int(context.answers.goal_code == "cardio_endurance"),
    )


class Workout(Protocol):
    started_at: datetime
    rpe: int | None
    high_fatigue: bool | None


def window_start(as_of: datetime, days: int) -> datetime:
    """Exclusive lower bound at the same local club time, including across DST."""
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return (as_of.astimezone(club_tz()) - timedelta(days=days)).astimezone(UTC)


def history_features(
    visits: Iterable[datetime], workouts: Iterable[Workout], as_of: datetime,
) -> HistoryFeatures | None:
    start = window_start(as_of, 90)
    recent = [visit for visit in visits if start < visit <= as_of]
    if len(recent) < 2:
        return None
    month = window_start(as_of, 30)
    sessions = [w for w in workouts if month < w.started_at <= as_of]
    efforts = [w.rpe for w in sessions if w.rpe is not None]
    fatigue = [w.high_fatigue for w in sessions if w.high_fatigue is not None]
    return HistoryFeatures(
        visits_30d=sum(visit > month for visit in recent),
        days_since_visit=calendar_days(max(recent), as_of),
        workouts_30d=len(sessions),
        mean_rpe_30d=sum(efforts) / len(efforts) if efforts else None,
        high_fatigue_fraction_30d=sum(fatigue) / len(fatigue) if fatigue else None,
    )
