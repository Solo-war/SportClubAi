import asyncio
import importlib.util
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.training import main as training_main
from backend.training import models, visit_models, workout_models  # noqa: F401
from backend.training.db import database
from backend.training.models import Base, Plan, PlanOption, PlanRequest, PlanVersion
from backend.training.outbox_relay import dispatch_outbox_batch, run_outbox_relay
from backend.training.visit_models import OutboxEvent, Visit


SERVICE_KEY = "outbox-relay-test-key"


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


@pytest.fixture
def training_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def training_db(training_engine):
    with Session(training_engine) as db:
        yield db


@pytest.fixture
def training_client(training_engine, monkeypatch):
    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    monkeypatch.setenv("SERVICE_KEY", SERVICE_KEY)
    monkeypatch.delenv("ENGAGEMENT_URL", raising=False)

    def test_database():
        with Session(training_engine) as db:
            yield db

    training_main.app.dependency_overrides[database] = test_database
    try:
        with TestClient(training_main.app) as client:
            yield client
    finally:
        training_main.app.dependency_overrides.clear()


@pytest.fixture
def seeded_active_plan(training_db):
    def _seed(*, status: str | None = "active", set_current: bool = True) -> tuple[UUID, UUID | None]:
        client_id = uuid4()
        plan = Plan(id=uuid4(), client_id=client_id, current_version_id=None)
        training_db.add(plan)
        if status is None:
            training_db.commit()
            return client_id, None

        request = PlanRequest(
            id=uuid4(),
            client_id=client_id,
            initiated_by=client_id,
            mode="new_plan",
            context_snapshot={},
            input_versions={},
            result_status="options_ready",
            diagnostics=[],
        )
        option = PlanOption(
            id=uuid4(),
            request_id=request.id,
            rank=1,
            template_key="strength_3",
            template_level="base",
            snapshot=[],
            explanation={},
        )
        training_db.add_all([request, option])
        training_db.flush()

        version = PlanVersion(
            id=uuid4(),
            plan_id=plan.id,
            version_no=1,
            source_option_id=option.id,
            status=status,
            input_versions={},
        )
        training_db.add(version)
        training_db.flush()
        if set_current:
            plan.current_version_id = version.id
        training_db.commit()
        return client_id, version.id

    return _seed


def _seed_outbox_event(
    db: Session,
    *,
    created_at: datetime | None = None,
    next_attempt_at: datetime | None = None,
    attempt_count: int = 0,
) -> OutboxEvent:
    now = datetime.now(timezone.utc)
    visit = Visit(
        id=uuid4(),
        client_id=uuid4(),
        staff_id=uuid4(),
        visited_at=now - timedelta(minutes=10),
    )
    db.add(visit)
    db.flush()
    event_id = uuid4()
    event = OutboxEvent(
        id=event_id,
        event_type="visit.confirmed",
        visit_id=visit.id,
        payload={
            "event_id": str(event_id),
            "client_id": str(visit.client_id),
            "visit_id": str(visit.id),
            "occurred_at": visit.visited_at.isoformat(),
        },
        created_at=created_at or now,
        next_attempt_at=next_attempt_at or now,
        attempt_count=attempt_count,
    )
    db.add(event)
    db.commit()
    return event


def test_dispatch_outbox_marks_delivered_and_skips_on_second_run(training_db):
    now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)
    event = _seed_outbox_event(training_db, created_at=now, next_attempt_at=now)
    sent_payloads: list[dict[str, str]] = []

    sent = dispatch_outbox_batch(training_db, sender=sent_payloads.append, now=now)

    assert sent == 1
    assert sent_payloads == [event.payload]
    training_db.refresh(event)
    assert event.delivered_at is not None
    assert _utc(event.delivered_at) == now
    assert event.last_error is None
    assert event.attempt_count == 0

    sent_again = dispatch_outbox_batch(
        training_db,
        sender=sent_payloads.append,
        now=now + timedelta(minutes=5),
    )
    assert sent_again == 0
    assert len(sent_payloads) == 1


def test_dispatch_outbox_schedules_backoff_on_failure(training_db):
    now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)
    event = _seed_outbox_event(training_db, created_at=now, next_attempt_at=now)

    def failing_sender(_payload: dict[str, str]) -> None:
        raise RuntimeError("engagement down")

    sent = dispatch_outbox_batch(training_db, sender=failing_sender, now=now)

    assert sent == 0
    training_db.refresh(event)
    assert event.delivered_at is None
    assert event.attempt_count == 1
    assert _utc(event.next_attempt_at) == now + timedelta(seconds=2)
    assert event.last_error is not None
    assert "engagement down" in event.last_error

    delivered_payloads: list[dict[str, str]] = []
    early_sent = dispatch_outbox_batch(
        training_db,
        sender=delivered_payloads.append,
        now=now + timedelta(seconds=1),
    )
    assert early_sent == 0
    assert delivered_payloads == []

    retry_time = now + timedelta(seconds=2)
    later_sent = dispatch_outbox_batch(
        training_db,
        sender=delivered_payloads.append,
        now=retry_time,
    )
    assert later_sent == 1
    assert delivered_payloads == [event.payload]
    training_db.refresh(event)
    assert event.delivered_at is not None
    assert _utc(event.delivered_at) == retry_time
    assert event.last_error is None
    assert event.attempt_count == 1


def test_dispatch_outbox_caps_backoff_and_truncates_error(training_db):
    now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)
    event = _seed_outbox_event(
        training_db,
        created_at=now,
        next_attempt_at=now,
        attempt_count=8,
    )

    def verbose_failure(_payload: dict[str, str]) -> None:
        raise RuntimeError("x" * 2000)

    sent = dispatch_outbox_batch(training_db, sender=verbose_failure, now=now)

    assert sent == 0
    training_db.refresh(event)
    assert event.attempt_count == 9
    assert _utc(event.next_attempt_at) == now + timedelta(seconds=300)
    assert event.last_error is not None
    assert len(event.last_error) <= 500


def test_dispatch_outbox_default_http_sender_orders_and_checks_2xx(training_db, monkeypatch):
    monkeypatch.setenv("ENGAGEMENT_URL", "http://engagement:8000/")
    monkeypatch.setenv("SERVICE_KEY", SERVICE_KEY)
    base = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)
    e1 = _seed_outbox_event(training_db, created_at=base + timedelta(seconds=1), next_attempt_at=base)
    e2 = _seed_outbox_event(training_db, created_at=base + timedelta(seconds=2), next_attempt_at=base)
    e3 = _seed_outbox_event(training_db, created_at=base + timedelta(seconds=3), next_attempt_at=base)

    calls: list[tuple[str, dict[str, str], dict[str, str], float]] = []

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, str], timeout: float):
        calls.append((url, headers, json, timeout))
        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request, json={"status": "processed"})

    monkeypatch.setattr("backend.training.outbox_relay.httpx.post", fake_post)

    first_batch = dispatch_outbox_batch(training_db, batch_size=2, now=base + timedelta(seconds=5))
    assert first_batch == 2
    assert [call[2]["event_id"] for call in calls] == [e1.payload["event_id"], e2.payload["event_id"]]
    assert calls[0][0] == "http://engagement:8000/internal/v1/events/visit-confirmed"
    assert calls[0][1] == {"X-Service-Key": SERVICE_KEY}
    assert calls[0][3] == 5

    def fake_error_post(url: str, *, headers: dict[str, str], json: dict[str, str], timeout: float):
        request = httpx.Request("POST", url)
        return httpx.Response(503, request=request, text="down")

    monkeypatch.setattr("backend.training.outbox_relay.httpx.post", fake_error_post)
    failed_batch = dispatch_outbox_batch(training_db, batch_size=2, now=base + timedelta(seconds=6))
    assert failed_batch == 0
    training_db.refresh(e3)
    assert e3.delivered_at is None
    assert e3.attempt_count == 1
    assert e3.last_error is not None


def test_internal_active_plan_summary_requires_service_key_and_reports_plan(training_client, seeded_active_plan):
    active_client, active_version = seeded_active_plan(status="active", set_current=True)
    paused_client, paused_version = seeded_active_plan(status="paused", set_current=True)
    superseded_client, _ = seeded_active_plan(status="superseded", set_current=True)
    unlinked_client, _ = seeded_active_plan(status="active", set_current=False)
    empty_client, _ = seeded_active_plan(status=None, set_current=False)
    unknown_client = uuid4()

    path = f"/internal/v1/clients/{active_client}/active-plan-summary"
    assert training_client.get(path).status_code == 403
    assert training_client.get(path, headers={"X-Service-Key": "wrong-key"}).status_code == 403

    headers = {"X-Service-Key": SERVICE_KEY}

    active_res = training_client.get(f"/internal/v1/clients/{active_client}/active-plan-summary", headers=headers)
    assert active_res.status_code == 200
    assert active_res.json() == {"has_current_plan": True, "plan_version_id": str(active_version)}

    paused_res = training_client.get(f"/internal/v1/clients/{paused_client}/active-plan-summary", headers=headers)
    assert paused_res.status_code == 200
    assert paused_res.json() == {"has_current_plan": True, "plan_version_id": str(paused_version)}

    for client_id in (superseded_client, unlinked_client, empty_client, unknown_client):
        res = training_client.get(f"/internal/v1/clients/{client_id}/active-plan-summary", headers=headers)
        assert res.status_code == 200
        assert res.json() == {"has_current_plan": False, "plan_version_id": None}


def test_training_lifespan_starts_and_stops_outbox_relay_only_when_configured(monkeypatch):
    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    monkeypatch.delenv("ENGAGEMENT_URL", raising=False)

    started: list[tuple[asyncio.Event, float]] = []
    finished = False
    cancelled = False

    async def fake_relay(stop_event: asyncio.Event, interval_seconds: float) -> None:
        nonlocal cancelled, finished
        started.append((stop_event, interval_seconds))
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            finished = True

    monkeypatch.setattr("backend.training.main.run_outbox_relay", fake_relay)

    with TestClient(training_main.app):
        assert started == []

    monkeypatch.setenv("ENGAGEMENT_URL", "http://engagement:8000")
    monkeypatch.setenv("ENGAGEMENT_RELAY_INTERVAL_SECONDS", "0.25")
    with TestClient(training_main.app):
        assert len(started) == 1
        stop_event, interval = started[0]
        assert interval == pytest.approx(0.25)
    assert stop_event.is_set()
    assert cancelled is True
    assert finished is True


def test_run_outbox_relay_recovers_from_batch_error_and_stops(monkeypatch):
    class _DummySession:
        def __enter__(self):
            return object()

        def __exit__(self, exc_type, exc, tb):
            return False

    attempts = 0
    stop_event = asyncio.Event()

    def fake_dispatch(_db) -> int:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient db error")
        stop_event.set()
        return 1

    monkeypatch.setattr("backend.training.outbox_relay.Session", _DummySession)
    monkeypatch.setattr("backend.training.outbox_relay.dispatch_outbox_batch", fake_dispatch)

    asyncio.run(run_outbox_relay(stop_event, interval_seconds=0.01))
    assert attempts == 2


def test_dispatch_outbox_handles_visits_default_columns(training_db):
    visit = Visit(
        id=uuid4(),
        client_id=uuid4(),
        staff_id=uuid4(),
        visited_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    training_db.add(visit)
    training_db.flush()
    event_id = uuid4()
    event = OutboxEvent(
        id=event_id,
        visit_id=visit.id,
        event_type="visit.confirmed",
        payload={
            "event_id": str(event_id),
            "client_id": str(visit.client_id),
            "visit_id": str(visit.id),
            "occurred_at": visit.visited_at.isoformat(),
        },
    )
    training_db.add(event)
    training_db.commit()

    assert event.attempt_count == 0
    assert event.delivered_at is None
    assert event.last_error is None

    delivered: list[dict[str, str]] = []
    sent = dispatch_outbox_batch(training_db, sender=delivered.append)
    assert sent == 1
    assert delivered == [event.payload]


def test_migration_0008_upgrade_and_downgrade():
    def _load(path: str):
        spec = importlib.util.spec_from_file_location(path, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    m0006 = _load("backend/training/migrations/versions/0006_confirmed_visits.py")
    m0008 = _load("backend/training/migrations/versions/0008_outbox_delivery.py")
    assert m0008.revision == "0008"
    assert m0008.down_revision == "0007"

    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            ctx = MigrationContext.configure(conn)
            with Operations.context(ctx):
                m0006.upgrade()
                m0008.upgrade()
                cols = {col["name"]: col for col in inspect(conn).get_columns("outbox_events")}
                indexes = {idx["name"] for idx in inspect(conn).get_indexes("outbox_events")}
                assert {"delivered_at", "attempt_count", "next_attempt_at", "last_error"} <= set(cols)
                assert cols["attempt_count"]["nullable"] is False
                assert cols["next_attempt_at"]["nullable"] is False
                assert "ix_outbox_pending" in indexes

                m0008.downgrade()
                cols_after = {col["name"] for col in inspect(conn).get_columns("outbox_events")}
                indexes_after = {idx["name"] for idx in inspect(conn).get_indexes("outbox_events")}
                assert {"delivered_at", "attempt_count", "next_attempt_at", "last_error"}.isdisjoint(cols_after)
                assert "ix_outbox_pending" not in indexes_after
    finally:
        engine.dispose()
