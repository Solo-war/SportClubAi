from datetime import datetime
from uuid import UUID

from sqlalchemy import select

from backend.engagement.campaigns import deliver_message_now, queue_due_campaign_messages
from backend.engagement.celery_app import celery_app
from backend.engagement.clock import ensure_utc
from backend.engagement.db import session_factory
from backend.engagement.models import Message


@celery_app.task(name="engagement.dispatch_due_campaigns")
def dispatch_due_campaigns(now_iso: str | None = None) -> list[str]:
    """Queue due messages and retry committed queued deliveries after broker failures."""
    now = ensure_utc(datetime.fromisoformat(now_iso)) if now_iso else None
    with session_factory()() as db:
        message_ids = queue_due_campaign_messages(db, now=now)
        queued = db.scalars(select(Message.id).where(Message.status == "queued")
                            .order_by(Message.created_at, Message.id).limit(100)).all()
    for mid in queued:
        if now_iso is None:
            deliver_message.delay(str(mid))
        else:
            deliver_message.delay(str(mid), now_iso=now_iso)
    return [str(mid) for mid in message_ids]


@celery_app.task(name="engagement.deliver_message")
def deliver_message(message_id: str, now_iso: str | None = None) -> str:
    """Execute pre-send verification and channel delivery for one queued message."""
    now = ensure_utc(datetime.fromisoformat(now_iso)) if now_iso else None
    with session_factory()() as db:
        return deliver_message_now(db, UUID(message_id), now=now)
