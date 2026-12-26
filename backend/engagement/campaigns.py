from collections.abc import Callable
from datetime import datetime
import os
import smtplib
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.common import ApiError
from backend.engagement.campaign_scope import campaign_membership
from backend.engagement.clock import absence_days, next_midnight_utc, utc_now
from backend.engagement.db import upsert_insert
from backend.engagement.mailer import UncertainDeliveryError, send_smtp_email
from backend.engagement.models import (
    ActivitySummary,
    Campaign,
    DeliveryAttempt,
    DeliveryPreference,
    Message,
)

EARLY_SIGNAL_DAYS = 7
EARLY_SIGNAL_RISK = 0.50
SLEEPING_DAYS_THRESHOLD = int(os.environ.get("SLEEPING_DAYS_THRESHOLD") or 14)
MAX_ERROR_LENGTH = 500
VALID_CHANNELS = ("inbox", "email")


def _sleeping_days_threshold() -> int:
    raw = os.environ.get("SLEEPING_DAYS_THRESHOLD")
    return int(raw) if raw else SLEEPING_DAYS_THRESHOLD


def effective_attendance_status(
    summary: ActivitySummary,
    now: datetime | None = None,
) -> tuple[str, bool]:
    """Return (effective_current_status, is_returning) for an ActivitySummary at `now`."""
    now_utc = utc_now(now)
    days = absence_days(summary.last_visited_at, now_utc)
    if days >= _sleeping_days_threshold():
        return "sleeping", False
    is_returning = (
        summary.current_status == "active"
        and summary.previous_status == "sleeping"
        and summary.returning_since is not None
    )
    return summary.current_status, is_returning


class AudienceCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    client_id: UUID
    days_absent: int
    eligible: bool
    early_signal: bool
    reason_codes: list[str]


def is_early_owl_signal(days_absent: int, risk_score: float | None) -> bool:
    """Return True when the early OWL retention threshold (7+ days and risk >= 0.50) holds."""
    return days_absent >= EARLY_SIGNAL_DAYS and risk_score is not None and risk_score >= EARLY_SIGNAL_RISK


def _effective_preferences(pref: DeliveryPreference | None) -> tuple[bool, bool, str | None]:
    if pref is None:
        return True, False, None
    email = (pref.email_address or "").strip() or None
    return bool(pref.inbox_enabled), bool(pref.email_enabled), email


def _channel_delivery_address(channel: str, pref: DeliveryPreference | None) -> tuple[bool, str | None]:
    inbox_on, email_on, email_addr = _effective_preferences(pref)
    if channel == "inbox":
        return inbox_on, None
    if channel == "email":
        return email_on and email_addr is not None, email_addr
    return False, None


def _usable_channels(campaign_channels: list[str], pref: DeliveryPreference | None) -> list[str]:
    ordered = [ch for ch in dict.fromkeys(campaign_channels) if ch in VALID_CHANNELS]
    return [ch for ch in ordered if _channel_delivery_address(ch, pref)[0]]


def _format_error(exc: Exception) -> str:
    detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return detail[:MAX_ERROR_LENGTH]


def _cancel_message(db: Session, message: Message, cancel_reason: str) -> str:
    message.status = "cancelled"
    message.cancel_reason = cancel_reason
    db.commit()
    return "cancelled"


def preview_campaign_audience(
    db: Session,
    campaign: Campaign,
    *,
    allowed_client_ids: set[UUID] | None = None,
    now: datetime | None = None,
) -> list[AudienceCandidate]:
    """Compute campaign audience preview with eligibility reasons and separate early OWL signal."""
    members = campaign_membership([campaign])[campaign.id]
    if allowed_client_ids is not None:
        members &= allowed_client_ids
    if not members:
        return []

    now_utc = utc_now(now)
    summary_stmt = select(ActivitySummary).where(ActivitySummary.client_id.in_(members))
    summaries = db.scalars(summary_stmt).all()
    if not summaries:
        return []

    client_ids = [s.client_id for s in summaries]
    prefs_by_client = {
        pref.client_id: pref
        for pref in db.scalars(
            select(DeliveryPreference).where(DeliveryPreference.client_id.in_(client_ids))
        ).all()
    }
    notified_by_client_period: dict[tuple[UUID, str], set[str]] = {}
    for msg in db.scalars(
        select(Message).where(
            Message.campaign_id == campaign.id,
            Message.client_id.in_(client_ids),
        )
    ).all():
        notified_by_client_period.setdefault(
            (msg.client_id, msg.absence_period_key), set()
        ).add(msg.channel)

    campaign_channels = [ch for ch in dict.fromkeys(campaign.channels) if ch in VALID_CHANNELS]
    candidates: list[AudienceCandidate] = []
    for summary in summaries:
        days = absence_days(summary.last_visited_at, now_utc)
        early_signal = is_early_owl_signal(days, summary.risk_score)
        enabled_channels = _usable_channels(campaign_channels, prefs_by_client.get(summary.client_id))
        already_channels = notified_by_client_period.get(
            (summary.client_id, summary.absence_period_key), set()
        )
        pending_channels = [ch for ch in enabled_channels if ch not in already_channels]

        if days >= campaign.absence_days_threshold:
            reason_codes = ["ABSENCE_THRESHOLD_REACHED"]
            if early_signal:
                reason_codes.append("EARLY_OWL_SIGNAL")
            if not enabled_channels:
                eligible = False
                reason_codes.append("NO_ENABLED_CHANNELS")
            elif not pending_channels:
                eligible = False
                reason_codes.append("ALREADY_NOTIFIED")
            else:
                eligible = True
        else:
            eligible = False
            reason_codes = ["BELOW_THRESHOLD"]
            if early_signal:
                reason_codes.append("EARLY_OWL_SIGNAL")

        candidates.append(
            AudienceCandidate(
                client_id=summary.client_id,
                days_absent=days,
                eligible=eligible,
                early_signal=early_signal,
                reason_codes=reason_codes,
            )
        )

    candidates.sort(key=lambda item: (-item.days_absent, str(item.client_id)))
    return candidates


def queue_due_campaign_messages(db: Session, *, now: datetime | None = None) -> list[UUID]:
    """Scan only due ActivitySummary rows, queue unique campaign messages, and advance next_check_at."""
    now_utc = utc_now(now)
    if db.scalar(select(ActivitySummary.client_id).where(ActivitySummary.next_check_at <= now_utc).limit(1)) is None:
        return []
    active_campaigns = list(db.scalars(
        select(Campaign)
        .where(Campaign.status == "active")
        .order_by(Campaign.absence_days_threshold, Campaign.id)
    ))
    try:
        membership = campaign_membership(active_campaigns)
    except ApiError as error:
        if error.status != 503:
            raise
        db.rollback()
        return []
    summaries = db.scalars(
        select(ActivitySummary)
        .where(ActivitySummary.next_check_at <= now_utc)
        .order_by(ActivitySummary.next_check_at, ActivitySummary.client_id)
        .with_for_update()
    ).all()
    if not summaries:
        return []

    prefs_by_client: dict[UUID, DeliveryPreference] = {}
    if active_campaigns:
        client_ids = [s.client_id for s in summaries]
        prefs_by_client = {
            pref.client_id: pref
            for pref in db.scalars(
                select(DeliveryPreference).where(DeliveryPreference.client_id.in_(client_ids))
            ).all()
        }

    created_ids: list[UUID] = []
    fallback_next_check = next_midnight_utc(1, now_utc)
    sleeping_threshold = _sleeping_days_threshold()

    for summary in summaries:
        days = absence_days(summary.last_visited_at, now_utc)
        if days >= sleeping_threshold and summary.current_status == "active":
            summary.previous_status = "active"
            summary.current_status = "sleeping"
            summary.returning_since = None
        pref = prefs_by_client.get(summary.client_id)

        for campaign in active_campaigns:
            if summary.client_id not in membership[campaign.id] or days < campaign.absence_days_threshold:
                continue
            for channel in _usable_channels(campaign.channels, pref):
                inserted_id = db.scalar(
                    upsert_insert(db, Message)
                    .values(
                        id=uuid4(),
                        client_id=summary.client_id,
                        campaign_id=campaign.id,
                        system_kind=None,
                        channel=channel,
                        absence_period_key=summary.absence_period_key,
                        status="queued",
                        subject=campaign.subject_template[:200],
                        body=campaign.body_template,
                        action_path=campaign.action_path,
                        reason_code="ABSENCE_THRESHOLD_REACHED",
                        cancel_reason=None,
                        read_at=None,
                        sent_at=None,
                        created_at=now_utc,
                    )
                    .on_conflict_do_nothing(
                        index_elements=[
                            Message.client_id,
                            Message.campaign_id,
                            Message.channel,
                            Message.absence_period_key,
                        ],
                        index_where=text("campaign_id IS NOT NULL"),
                    )
                    .returning(Message.id)
                )
                if inserted_id is not None:
                    created_ids.append(inserted_id)

        upcoming_thresholds = [
            threshold_at
            for threshold_at in (
                next_midnight_utc(campaign.absence_days_threshold, summary.last_visited_at)
                for campaign in active_campaigns if summary.client_id in membership[campaign.id]
            )
            if threshold_at > now_utc
        ]
        if summary.current_status == "active":
            sleeping_at = next_midnight_utc(sleeping_threshold, summary.last_visited_at)
            if sleeping_at > now_utc:
                upcoming_thresholds.append(sleeping_at)
        summary.next_check_at = min(upcoming_thresholds) if upcoming_thresholds else fallback_next_check

    db.commit()
    return created_ids


def deliver_message_now(
    db: Session,
    message_id: UUID,
    *,
    send_email: Callable[[str, str, str], None] | None = None,
    now: datetime | None = None,
) -> str:
    """Verify scope before locking, then lock queued message and execute delivery."""
    now_utc = utc_now(now)
    preview_message = db.scalar(select(Message).where(Message.id == message_id)
                                .execution_options(populate_existing=True))
    if preview_message is None:
        return "missing"
    if preview_message.status != "queued":
        return preview_message.status

    members: set[UUID] | None = None
    checked_campaign_key: tuple[UUID, UUID | None, str] | None = None
    if preview_message.campaign_id is not None:
        preview_campaign = db.scalar(
            select(Campaign)
            .where(Campaign.id == preview_message.campaign_id)
            .execution_options(populate_existing=True)
        )
        if preview_campaign is not None and preview_campaign.status == "active":
            checked_campaign_key = (preview_campaign.id, preview_campaign.owner_id, preview_campaign.scope)
            db.rollback()
            try:
                members = campaign_membership([preview_campaign])[preview_campaign.id]
            except ApiError as error:
                if error.status != 503:
                    raise
                return "queued"

    message = db.scalar(select(Message).where(Message.id == message_id).with_for_update()
                        .execution_options(populate_existing=True))
    if message is None:
        return "missing"
    if message.status != "queued":
        return message.status

    campaign = None
    if message.campaign_id is not None:
        campaign = db.scalar(
            select(Campaign)
            .where(Campaign.id == message.campaign_id)
            .execution_options(populate_existing=True)
        )
        if campaign is None or campaign.status != "active":
            return _cancel_message(db, message, "CAMPAIGN_PAUSED")

    if campaign is not None:
        current_key = (campaign.id, campaign.owner_id, campaign.scope)
        if members is None or checked_campaign_key != current_key:
            try:
                members = campaign_membership([campaign])[campaign.id]
            except ApiError as error:
                if error.status != 503:
                    raise
                db.rollback()
                return "queued"
        if message.client_id not in members:
            return _cancel_message(db, message, "SCOPE_REVOKED")
        if message.channel not in campaign.channels:
            return _cancel_message(db, message, "CHANNEL_DISABLED")

    summary = db.scalar(
        select(ActivitySummary)
        .where(ActivitySummary.client_id == message.client_id)
        .execution_options(populate_existing=True)
    )
    if summary is None or summary.absence_period_key != message.absence_period_key:
        return _cancel_message(db, message, "RETURN_VISIT_CONFIRMED")

    pref = db.scalar(
        select(DeliveryPreference)
        .where(DeliveryPreference.client_id == message.client_id)
        .execution_options(populate_existing=True)
    )
    channel_ok, email_address = _channel_delivery_address(message.channel, pref)
    if not channel_ok:
        return _cancel_message(db, message, "CHANNEL_DISABLED")

    if message.channel == "inbox":
        message.status = "sent"
        message.sent_at = now_utc
        db.commit()
        return "sent"

    if message.channel == "email":
        assert email_address is not None
        deliver_email = send_email or send_smtp_email
        try:
            deliver_email(email_address, message.subject, message.body)
        except UncertainDeliveryError as exc:
            db.add(
                DeliveryAttempt(
                    id=uuid4(),
                    message_id=message.id,
                    channel="email",
                    status="uncertain",
                    error_message=_format_error(exc),
                    attempted_at=now_utc,
                )
            )
            message.status = "uncertain"
            db.commit()
            return "uncertain"
        except (smtplib.SMTPException, OSError, ValueError) as exc:
            db.add(
                DeliveryAttempt(
                    id=uuid4(),
                    message_id=message.id,
                    channel="email",
                    status="failed",
                    error_message=_format_error(exc),
                    attempted_at=now_utc,
                )
            )
            message.status = "failed"
            db.commit()
            return "failed"

        db.add(
            DeliveryAttempt(
                id=uuid4(),
                message_id=message.id,
                channel="email",
                status="succeeded",
                error_message=None,
                attempted_at=now_utc,
            )
        )
        message.status = "sent"
        message.sent_at = now_utc
        db.commit()
        return "sent"

    return _cancel_message(db, message, "CHANNEL_DISABLED")
