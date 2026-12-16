from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.engagement.db import Base
from backend.engagement.models import ActivitySummary, DeliveryPreference, DemoSeedEvent, ProcessedEvent
from backend.engagement.seed_ml_clients import import_visits


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with engine.connect() as connection, connection.begin():
        with Session(connection, join_transaction_mode='create_savepoint') as session:
            yield session
    engine.dispose()


def manifest(*clients):
    events = []
    for client in clients:
        for event in client.events:
            events.append(event)
    return SimpleNamespace(clients=clients, events=events, data_source='synthetic_v1')


def demo_client():
    cid = uuid4()
    return SimpleNamespace(client_id=cid, events=[{
        'event_id': str(uuid4()), 'client_id': str(cid), 'visit_id': str(uuid4()),
        'occurred_at': '2026-01-01T10:00:00Z',
    }])


def test_foreign_event_collision_fails_without_acknowledgement(db):
    client = demo_client()
    db.add(ProcessedEvent(event_id=UUID(client.events[0]['event_id']), event_type='other'))
    db.flush()
    with pytest.raises(SystemExit, match='Конфликт'):
        import_visits(db, manifest(client))
    assert db.get(ActivitySummary, client.client_id) is None


def test_verified_replay_allows_new_clients_without_overwriting_preferences(db):
    first, second = demo_client(), demo_client()
    import_visits(db, manifest(first))
    pref = db.get(DeliveryPreference, first.client_id)
    pref.inbox_enabled = True
    db.flush()
    import_visits(db, manifest(first, second))
    assert db.get(DeliveryPreference, first.client_id).inbox_enabled is True
    assert db.get(ActivitySummary, second.client_id) is not None
    assert len(db.scalars(select(ProcessedEvent)).all()) == 2


def test_changed_payload_or_missing_summary_fails_closed(db):
    client = demo_client()
    import_visits(db, manifest(client))
    client.events[0]['occurred_at'] = '2026-01-02T10:00:00Z'
    with pytest.raises(SystemExit, match='Конфликт'):
        import_visits(db, manifest(client))
    client.events[0]['occurred_at'] = '2026-01-01T10:00:00Z'
    db.delete(db.get(ActivitySummary, client.client_id))
    db.flush()
    with pytest.raises(SystemExit, match='Конфликт'):
        import_visits(db, manifest(client))


def test_missing_ledger_for_existing_processed_event_fails_closed(db):
    client = demo_client()
    db.add(ProcessedEvent(event_id=UUID(client.events[0]['event_id']), event_type='visit.confirmed'))
    db.flush()
    with pytest.raises(SystemExit, match='Конфликт'):
        import_visits(db, manifest(client))


def test_replay_does_not_restore_older_visit_or_change_user_preferences(db):
    client = demo_client()
    import_visits(db, manifest(client))
    summary = db.get(ActivitySummary, client.client_id)
    later = datetime(2026, 2, 1, tzinfo=timezone.utc)
    summary.last_visited_at = later
    preference = db.get(DeliveryPreference, client.client_id)
    preference.inbox_enabled = True
    db.flush()
    import_visits(db, manifest(client))
    assert db.get(ActivitySummary, client.client_id).last_visited_at.replace(tzinfo=timezone.utc) == later
    assert db.get(DeliveryPreference, client.client_id).inbox_enabled is True


def test_nested_session_commits_final_ledger_before_exit():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    client = demo_client()
    with engine.begin() as connection:
        with Session(connection, join_transaction_mode='create_savepoint') as session:
            import_visits(session, manifest(client))
        with Session(connection) as session:
            assert session.get(DemoSeedEvent, UUID(client.events[0]['event_id'])) is not None
    engine.dispose()
