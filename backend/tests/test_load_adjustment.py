from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.plan_contract import RepeatedPrescription, TimedPrescription
from backend.training.load_adjustment import evaluate_load_signal, reduce_prescription


NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
VERSION = uuid4()


def workout(*, started_at=NOW, version=VERSION, rpe=None, high_fatigue=None):
    return SimpleNamespace(
        plan_version_id=version, started_at=started_at, rpe=rpe, high_fatigue=high_fatigue,
    )


@pytest.mark.parametrize(("rpe", "high_fatigue", "status", "reasons"), [
    (7, False, "no_options", ["NO_LOAD_SIGNAL"]),
    (0, None, "no_options", ["NO_LOAD_SIGNAL"]),
    (None, False, "no_options", ["NO_LOAD_SIGNAL"]),
    (None, None, "needs_info", ["LOAD_SIGNALS_UNKNOWN"]),
    (8, False, "adjust", ["HIGH_RPE"]),
    (None, True, "adjust", ["HIGH_FATIGUE"]),
    (7, True, "adjust", ["HIGH_FATIGUE"]),
    (10, True, "adjust", ["HIGH_RPE", "HIGH_FATIGUE"]),
])
def test_signal_distinguishes_zero_false_and_unknown(rpe, high_fatigue, status, reasons):
    result = evaluate_load_signal(workout(rpe=rpe, high_fatigue=high_fatigue), VERSION, NOW)
    assert result.status == status
    assert result.reason_codes == reasons


def test_seven_day_window_includes_boundary_and_compares_instants():
    boundary = (NOW - timedelta(days=7)).astimezone(timezone(timedelta(hours=7)))
    assert evaluate_load_signal(workout(started_at=boundary, rpe=8), VERSION, NOW).status == "adjust"
    older = workout(started_at=boundary - timedelta(microseconds=1), rpe=8)
    assert evaluate_load_signal(older, VERSION, NOW).reason_codes == ["WORKOUT_TOO_OLD"]
    future = workout(started_at=NOW + timedelta(microseconds=1), rpe=8)
    assert evaluate_load_signal(future, VERSION, NOW).reason_codes == ["WORKOUT_NOT_CURRENT"]
    assert evaluate_load_signal(workout(version=uuid4(), rpe=8), VERSION, NOW).reason_codes == ["WORKOUT_NOT_CURRENT"]


@pytest.mark.parametrize(("prescription", "measure", "expected"), [
    (TimedPrescription(kind="timed", sets=3, duration_seconds=27, rest_seconds=15), "duration_seconds", 21),
    (RepeatedPrescription(kind="reps", sets=2, reps=8), "reps", 6),
    (RepeatedPrescription(kind="reps", sets=1, reps=2), "reps", 1),
    (TimedPrescription(kind="timed", sets=3, duration_seconds=1), "duration_seconds", 1),
])
def test_demo_reduces_one_parameter_with_integer_rounding(prescription, measure, expected):
    assert reduce_prescription(prescription).model_dump() == prescription.model_dump() | {measure: expected}
