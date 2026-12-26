"""Consume Training's historical outbox in order without live notifications."""
from collections import defaultdict
from hashlib import sha256
import json

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.demo.seed_ml_clients import Manifest, parser
from backend.engagement.db import engine
from backend.engagement.ingestion import VisitConfirmedEvent, ingest_visit_confirmed
from backend.engagement.clock import ensure_utc
from backend.engagement.models import ActivitySummary, Campaign, DeliveryPreference, DemoSeedEvent, Message, ProcessedEvent


def check_campaigns(db):
    if db.scalar(select(Campaign.id).where(Campaign.status == "active").limit(1)):
        raise SystemExit("Обнаружена активная кампания. Учебная загрузка остановлена.")


def import_visits(db, manifest):
    check_campaigns(db)
    events = [VisitConfirmedEvent.model_validate(row) for row in manifest.events]
    ids = [client.client_id for client in manifest.clients]
    event_ids = [event.event_id for event in events]
    if len(set(ids)) != len(ids) or len(set(event_ids)) != len(event_ids) or any(event.client_id not in ids for event in events):
        raise SystemExit("Конфликт идентификаторов манифеста")
    processed = {row.event_id: row for row in db.scalars(select(ProcessedEvent).where(ProcessedEvent.event_id.in_(event_ids)))}
    ledger = {row.event_id: row for row in db.scalars(select(DemoSeedEvent).where(DemoSeedEvent.event_id.in_(event_ids)))}
    grouped = defaultdict(list)
    for event in events:
        grouped[event.client_id].append(event)

    def digest(event):
        payload = json.dumps(event.model_dump(mode='json'), sort_keys=True, separators=(',', ':'))
        return sha256(payload.encode()).hexdigest()

    new_events = []
    for cid in ids:
        client_events = grouped[cid]
        if not client_events:
            raise SystemExit("Конфликт: у учебного клиента нет событий")
        existing = [event for event in client_events if event.event_id in processed or event.event_id in ledger]
        if existing and len(existing) != len(client_events):
            raise SystemExit("Конфликт: частичная история клиента не подтверждена")
        if existing:
            for event in existing:
                entry, seen = ledger.get(event.event_id), processed.get(event.event_id)
                if (entry is None or seen is None or seen.event_type != 'visit.confirmed'
                        or entry.client_id != cid or entry.seed_version != manifest.data_source
                        or entry.payload_sha256 != digest(event)):
                    raise SystemExit("Конфликт происхождения события")
            summary, preference = db.get(ActivitySummary, cid), db.get(DeliveryPreference, cid)
            latest = max(ensure_utc(event.occurred_at) for event in existing)
            if summary is None or preference is None or ensure_utc(summary.last_visited_at) < latest:
                raise SystemExit("Конфликт: неполная сохранённая история клиента")
        else:
            if (db.get(ActivitySummary, cid) is not None or db.get(DeliveryPreference, cid) is not None
                    or db.scalar(select(Message.id).where(Message.client_id == cid).limit(1)) is not None):
                raise SystemExit("Конфликт UUID клиента в Engagement")
            db.add(DeliveryPreference(client_id=cid, email_enabled=False, inbox_enabled=False))
            new_events.extend(client_events)
    db.flush()
    for event in sorted(new_events, key=lambda event: (event.occurred_at, str(event.event_id))):
        # Importing history is not a real-time return to the club.
        result = ingest_visit_confirmed(db, event, has_plan_lookup=lambda _: False)
        if result.status != 'processed':
            raise SystemExit("Конфликт: событие уже обработано")
        db.add(DemoSeedEvent(event_id=event.event_id, client_id=event.client_id,
                             payload_sha256=digest(event), seed_version=manifest.data_source))
        db.flush()
    # Ingestion commits its own savepoint before the ledger row is written.
    # Close the final savepoint so the outer transaction persists the last row too.
    db.commit()


def main():
    path = parser().parse_args().manifest
    manifest = Manifest.load(path)
    if not manifest.events:
        raise SystemExit("Сначала выгрузите события из Training")
    # Keep ingestion's per-event commits inside one local transaction, including preferences.
    with engine().begin() as connection:
        connection.execute(text("LOCK TABLE campaigns IN SHARE MODE"))
        with Session(connection, join_transaction_mode="create_savepoint") as db:
            import_visits(db, manifest)
    manifest.ingested = True
    manifest.save(path)
    print(f"Engagement: обработано или уже известно {len(manifest.events)} событий")


if __name__ == "__main__":
    main()
