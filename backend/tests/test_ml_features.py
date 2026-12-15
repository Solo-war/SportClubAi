from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.training.db import database
from backend.training.main import app
from backend.training.visit_models import Visit
from backend.training.workout_models import WorkoutSession


PATH = "/internal/v1/ml/history-features"
AS_OF = datetime(2026, 12, 15, 17, 20, tzinfo=timezone.utc)
HEADERS = {"X-Service-Key": "history-test-key"}


@pytest.fixture
def training(monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Asia/Novosibirsk")
    monkeypatch.setenv("SERVICE_KEY", HEADERS["X-Service-Key"])
    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    monkeypatch.delenv("ENGAGEMENT_URL", raising=False)
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    Visit.__table__.create(engine)
    WorkoutSession.__table__.create(engine)

    def test_database():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, database, test_database)
    with TestClient(app) as web:
        yield web, engine
    engine.dispose()


def request_features(web, client_ids, *, as_of=AS_OF.isoformat(), headers=HEADERS):
    return web.post(
        PATH, headers=headers,
        json={"as_of": as_of, "client_ids": [str(client_id) for client_id in client_ids]},
    )


def visit(client_id, occurred_at, *, recorded_at=None):
    return Visit(
        client_id=client_id, staff_id=uuid4(), visited_at=occurred_at,
        recorded_at=recorded_at or occurred_at,
    )


def workout(client_id, occurred_at, *, rpe=None, high_fatigue=None, recorded_at=None):
    return WorkoutSession(
        client_id=client_id, plan_version_id=uuid4(), plan_session_id=uuid4(),
        started_at=occurred_at, recorded_at=recorded_at or occurred_at,
        rpe=rpe, high_fatigue=high_fatigue,
    )


def save(engine, rows):
    with Session(engine) as db, db.begin():
        db.add_all(rows)


@pytest.mark.parametrize("headers", [{}, {"X-Service-Key": "wrong"}])
def test_history_requires_service_key(training, headers):
    web, _ = training
    response = request_features(web, [uuid4()], headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_history_bounds_batch_size_and_accepts_empty_batch(training):
    web, _ = training
    response = request_features(web, [])
    assert response.status_code == 200
    assert response.json() == {"as_of": "2026-12-15T17:20:00Z", "items": []}

    response = request_features(web, [uuid4() for _ in range(101)])
    assert response.status_code == 422


@pytest.mark.parametrize("as_of", ["2026-12-15T17:20:00", "2026-12-15T17:20:00+0000", 1_798_475_200])
def test_history_requires_rfc3339_time_with_offset(training, as_of):
    web, _ = training
    assert request_features(web, [], as_of=as_of).status_code == 422


def test_history_returns_100_clients_in_one_database_snapshot(training):
    web, engine = training
    client_ids = [uuid4() for _ in range(100)]
    save(engine, [
        row
        for i, client_id in enumerate(client_ids)
        for row in (
            visit(client_id, AS_OF - timedelta(days=35)),
            visit(client_id, AS_OF - timedelta(minutes=25)),
            workout(client_id, AS_OF - timedelta(minutes=25), rpe=i % 11, high_fatigue=False),
            workout(client_id, AS_OF, high_fatigue=bool(i % 2)),
        )
    ])
    statements = []

    @event.listens_for(engine, "before_cursor_execute")
    def collect_queries(_, __, statement, *args):
        statements.append(statement)

    response = request_features(web, client_ids)
    assert response.status_code == 200, response.text
    assert response.json()["items"] == [
        {
            "client_id": str(client_id), "status": "ready",
            "features": {
                "visits_30d": 1, "days_since_visit": 1, "workouts_30d": 2,
                "mean_rpe_30d": i % 11, "high_fatigue_fraction_30d": 0.5 if i % 2 else 0,
            },
        }
        for i, client_id in enumerate(client_ids)
    ]
    assert len(statements) == 1


def test_history_requires_two_recent_confirmed_visits(training):
    web, engine = training
    one_recent, empty, ready = uuid4(), uuid4(), uuid4()
    save(engine, [
        visit(one_recent, AS_OF - timedelta(days=90)),
        visit(one_recent, AS_OF - timedelta(days=40)),
        workout(one_recent, AS_OF, rpe=10),
        visit(ready, AS_OF - timedelta(days=90) + timedelta(seconds=1)),
        visit(ready, AS_OF - timedelta(days=30)),
        workout(ready, AS_OF - timedelta(days=30), rpe=10, high_fatigue=True),
        workout(ready, AS_OF - timedelta(days=30) + timedelta(seconds=1)),
    ])

    response = request_features(web, [one_recent, empty, ready])
    assert response.status_code == 200, response.text
    assert response.json()["items"] == [
        {"client_id": str(one_recent), "status": "insufficient_history", "features": None},
        {"client_id": str(empty), "status": "insufficient_history", "features": None},
        {
            "client_id": str(ready), "status": "ready",
            "features": {
                "visits_30d": 0, "days_since_visit": 30, "workouts_30d": 1,
                "mean_rpe_30d": None, "high_fatigue_fraction_30d": None,
            },
        },
    ]


def test_history_excludes_future_and_later_recorded_events(training):
    web, engine = training
    client_id = uuid4()
    save(engine, [visit(client_id, AS_OF - timedelta(days=60)), visit(client_id, AS_OF)])
    before = request_features(web, [client_id])
    assert before.status_code == 200, before.text
    assert before.json()["items"][0]["features"] == {
        "visits_30d": 1, "days_since_visit": 0, "workouts_30d": 0,
        "mean_rpe_30d": None, "high_fatigue_fraction_30d": None,
    }

    later = AS_OF + timedelta(seconds=1)
    save(engine, [
        visit(client_id, later),
        visit(client_id, AS_OF, recorded_at=later),
        workout(client_id, later, rpe=7),
        workout(client_id, AS_OF, recorded_at=later, high_fatigue=True),
    ])

    after = request_features(web, [client_id], as_of="2026-12-16T00:20:00+07:00")
    assert after.status_code == 200, after.text
    assert after.json() == before.json()


def test_history_uses_club_time_for_window_when_offset_changes(training, monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Europe/Berlin")
    web, engine = training
    client_id = uuid4()
    save(engine, [
        visit(client_id, datetime(2026, 3, 16, 12, 30, tzinfo=timezone.utc)),
        visit(client_id, datetime(2026, 3, 16, 13, 30, tzinfo=timezone.utc)),
        workout(client_id, datetime(2026, 3, 16, 12, 30, tzinfo=timezone.utc), rpe=10),
        workout(client_id, datetime(2026, 3, 16, 13, 30, tzinfo=timezone.utc), rpe=4),
    ])

    response = request_features(web, [client_id], as_of="2026-04-15T12:00:00Z")
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["features"] == {
        "visits_30d": 1, "days_since_visit": 30, "workouts_30d": 1,
        "mean_rpe_30d": 4, "high_fatigue_fraction_30d": None,
    }


def test_history_helper_enforces_batch_size_and_aware_time(training):
    from backend.training.ml_features import get_history_features

    _, engine = training
    with Session(engine) as db:
        with pytest.raises(ValueError):
            get_history_features(db, [uuid4() for _ in range(101)], AS_OF)
        with pytest.raises(ValueError):
            get_history_features(db, [], AS_OF.replace(tzinfo=None))
