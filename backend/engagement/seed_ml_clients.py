"""Consume Training's historical outbox in order without live notifications."""
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.demo.seed_ml_clients import Manifest, parser
from backend.engagement.db import engine
from backend.engagement.ingestion import VisitConfirmedEvent, ingest_visit_confirmed
from backend.engagement.models import ActivitySummary, Campaign, DeliveryPreference, Message, ProcessedEvent


def check_campaigns(db):
    if db.scalar(select(Campaign.id).where(Campaign.status == "active").limit(1)):
        raise SystemExit("Обнаружена активная кампания. Учебная загрузка остановлена.")


def import_visits(db, manifest):
    check_campaigns(db)
    events = [VisitConfirmedEvent.model_validate(row) for row in manifest.events]
    ids = [client.client_id for client in manifest.clients]
    if db.scalar(select(Message.id).where(Message.client_id.in_(ids)).limit(1)):
        raise SystemExit("UUID уже используется в сообщениях Engagement")
    known = set(db.scalars(select(ProcessedEvent.event_id).where(
        ProcessedEvent.event_id.in_([event.event_id for event in events])
    )))
    if known:
        # Preferences and all events commit atomically, so a partially known set is foreign.
        if len(known) != len(events):
            raise SystemExit("Конфликт UUID обработанных событий")
        return

    for model in (ActivitySummary, DeliveryPreference):
        if db.scalar(select(model.client_id).where(model.client_id.in_(ids)).limit(1)):
            raise SystemExit("UUID уже используется в Engagement")
    db.add_all(DeliveryPreference(client_id=cid, email_enabled=False, inbox_enabled=False) for cid in ids)
    for event in events:
        # Importing history is not a real-time return to the club.
        ingest_visit_confirmed(db, event, has_plan_lookup=lambda _: False)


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
