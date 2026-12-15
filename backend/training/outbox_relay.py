import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import logging
import os

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from backend.common import internal_headers
from backend.training.db import Session
from backend.training.visit_models import OutboxEvent


logger = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 300
MAX_ERROR_LENGTH = 500
OUTBOX_TIMEOUT_SECONDS = 5.0


def _normalize_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _send_visit_confirmed(payload: dict[str, str]) -> None:
    base_url = os.environ["ENGAGEMENT_URL"].rstrip("/")
    response = httpx.post(
        f"{base_url}/internal/v1/events/visit-confirmed",
        headers=internal_headers(),
        json=payload,
        timeout=OUTBOX_TIMEOUT_SECONDS,
    )
    if not 200 <= response.status_code < 300:
        raise httpx.HTTPStatusError(
            f"Unexpected status {response.status_code}",
            request=response.request,
            response=response,
        )


def dispatch_outbox_batch(
    db: OrmSession,
    *,
    sender: Callable[[dict[str, str]], None] | None = None,
    batch_size: int = 20,
    now: datetime | None = None,
) -> int:
    """Deliver a locked batch of due outbox events and persist delivery or backoff state."""
    current_time = _normalize_utc(now)
    deliver = sender or _send_visit_confirmed
    pending = db.scalars(
        select(OutboxEvent)
        .where(
            OutboxEvent.delivered_at.is_(None),
            OutboxEvent.next_attempt_at <= current_time,
        )
        .order_by(OutboxEvent.created_at, OutboxEvent.id)
        .with_for_update(skip_locked=True)
        .limit(batch_size)
    ).all()

    sent = 0
    for row in pending:
        try:
            deliver(row.payload)
        except Exception as error:
            attempt_count = (row.attempt_count or 0) + 1
            delay_seconds = min(MAX_BACKOFF_SECONDS, 2 ** min(attempt_count, 9))
            detail = f"{type(error).__name__}: {error}" if str(error) else type(error).__name__
            row.attempt_count = attempt_count
            row.next_attempt_at = current_time + timedelta(seconds=delay_seconds)
            row.last_error = detail[:MAX_ERROR_LENGTH]
        else:
            row.delivered_at = current_time
            row.last_error = None
            sent += 1

    db.commit()
    return sent


def _dispatch_once() -> int:
    with Session() as db:
        return dispatch_outbox_batch(db)


async def run_outbox_relay(stop_event: asyncio.Event, interval_seconds: float) -> None:
    """Poll outbox_events on a background interval until stop_event is set or cancelled."""
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(_dispatch_once)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Training outbox relay batch failed")
        if stop_event.is_set():
            break
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except TimeoutError:
            continue
