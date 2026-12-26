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
    UniqueConstraint,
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


class DemoSeedEvent(Base):
    __tablename__ = "demo_seed_events"

    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    client_id: Mapped[UUID]
    payload_sha256: Mapped[str] = mapped_column(String(64))
    seed_version: Mapped[str] = mapped_column(String(32))


class ActivitySummary(Base):
    __tablename__ = "activity_summaries"
    __table_args__ = (
        Index("ix_activity_summaries_next_check", "next_check_at"),
        CheckConstraint("current_status IN ('active', 'sleeping')", name="ck_activity_summaries_current_status"),
        CheckConstraint(
            "previous_status IS NULL OR previous_status IN ('active', 'sleeping')",
            name="ck_activity_summaries_previous_status",
        ),
    )

    client_id: Mapped[UUID] = mapped_column(primary_key=True)
    last_visit_id: Mapped[UUID]
    last_visited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    absence_period_key: Mapped[str] = mapped_column(Text)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    current_status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    previous_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    returning_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    risk_source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    risk_model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    risk_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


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
        CheckConstraint(
            "(scope = 'legacy' AND owner_id IS NULL AND status = 'paused') "
            "OR (scope IN ('assigned', 'club') AND owner_id IS NOT NULL)",
            name="ck_campaigns_scope_owner",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(160))
    owner_id: Mapped[UUID | None] = mapped_column(nullable=True)
    scope: Mapped[str] = mapped_column(String(16), default="legacy", server_default="legacy")
    pause_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="paused", server_default="paused")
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


class RiskUpdate(Base):
    __tablename__ = "risk_updates"
    __table_args__ = (
        UniqueConstraint("client_id", "evidence_key", name="uq_risk_updates_client_evidence"),
        CheckConstraint("operation IN ('set_prior', 'bayesian_update')", name="ck_risk_updates_operation"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID] = mapped_column(index=True)
    staff_id: Mapped[UUID]
    operation: Mapped[str] = mapped_column(String(32))
    evidence_key: Mapped[str] = mapped_column(String(160))
    prior_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    posterior_score: Mapped[float] = mapped_column(Float)
    p_e_given_h: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_e_given_not_h: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence_source: Mapped[str] = mapped_column(String(160))
    model_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )


class RetentionDecision(Base):
    __tablename__ = "retention_decisions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID] = mapped_column(index=True)
    staff_id: Mapped[UUID]
    weight_profile: Mapped[str] = mapped_column(String(40))
    weights: Mapped[dict[str, float]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    available_channels: Mapped[list[str]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    candidates_snapshot: Mapped[list[dict]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    pareto_ids: Mapped[list[str]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    ranked_results: Mapped[list[dict]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    recommended_strategy: Mapped[str | None] = mapped_column(String(64), nullable=True)
    close_call: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    model_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
