from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.engagement.db import Base


class ProcessedEvent(Base):
    __tablename__ = "processed_events"

    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(Text)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )


class ActivitySummary(Base):
    __tablename__ = "activity_summaries"
    __table_args__ = (Index("ix_activity_summaries_next_check", "next_check_at"),)

    client_id: Mapped[UUID] = mapped_column(primary_key=True)
    last_visit_id: Mapped[UUID]
    last_visited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    absence_period_key: Mapped[str] = mapped_column(Text)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DeliveryPreference(Base):
    __tablename__ = "delivery_preferences"

    client_id: Mapped[UUID] = mapped_column(primary_key=True)
    inbox_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    email_address: Mapped[str | None] = mapped_column(String(254), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=func.now(),
    )


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (
        CheckConstraint("absence_days_threshold >= 1", name="ck_campaigns_threshold_positive"),
        CheckConstraint("status IN ('active', 'paused')", name="ck_campaigns_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    absence_days_threshold: Mapped[int] = mapped_column(Integer, default=14, server_default="14")
    channels: Mapped[list[str]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    subject_template: Mapped[str] = mapped_column(String(200))
    body_template: Mapped[str] = mapped_column(Text)
    action_path: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=func.now(),
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("channel IN ('inbox', 'email')", name="ck_messages_channel"),
        CheckConstraint(
            "status IN ('queued', 'sent', 'cancelled', 'failed', 'uncertain')",
            name="ck_messages_status",
        ),
        Index(
            "uq_messages_campaign_logical",
            "client_id",
            "campaign_id",
            "channel",
            "absence_period_key",
            unique=True,
            postgresql_where=text("campaign_id IS NOT NULL"),
            sqlite_where=text("campaign_id IS NOT NULL"),
        ),
        Index(
            "uq_messages_system_logical",
            "client_id",
            "system_kind",
            "channel",
            "absence_period_key",
            unique=True,
            postgresql_where=text("system_kind IS NOT NULL"),
            sqlite_where=text("system_kind IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID] = mapped_column(index=True)
    campaign_id: Mapped[UUID | None] = mapped_column(ForeignKey("campaigns.id"), nullable=True)
    system_kind: Mapped[str | None] = mapped_column(String(40), nullable=True)
    channel: Mapped[str] = mapped_column(String(16))
    absence_period_key: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    action_path: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reason_code: Mapped[str] = mapped_column(String(64))
    cancel_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )


class DeliveryAttempt(Base):
    __tablename__ = "delivery_attempts"
    __table_args__ = (
        CheckConstraint("channel IN ('inbox', 'email')", name="ck_delivery_attempts_channel"),
        CheckConstraint("status IN ('succeeded', 'failed', 'uncertain')", name="ck_delivery_attempts_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    message_id: Mapped[UUID] = mapped_column(ForeignKey("messages.id"), index=True)
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20))
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
