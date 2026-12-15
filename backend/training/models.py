from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class PlanRequest(Base):
    __tablename__ = "plan_requests"
    __table_args__ = (
        CheckConstraint(
            "((((mode = 'new_plan' AND base_plan_version_id IS NULL AND item_id IS NULL) OR "
            "(mode = 'replace_item' AND base_plan_version_id IS NOT NULL AND item_id IS NOT NULL)) "
            "AND workout_id IS NULL AND load_adjustment_snapshot IS NULL AND soft_return_snapshot IS NULL) OR "
            "(mode = 'adjust_load' AND base_plan_version_id IS NOT NULL AND item_id IS NULL "
            "AND workout_id IS NOT NULL AND load_adjustment_snapshot IS NOT NULL AND soft_return_snapshot IS NULL) OR "
            "(mode = 'soft_return' AND base_plan_version_id IS NOT NULL AND item_id IS NULL "
            "AND workout_id IS NULL AND load_adjustment_snapshot IS NULL AND soft_return_snapshot IS NOT NULL))",
            name="ck_plan_request_mode_fields",
        ),
        CheckConstraint(
            "(mode NOT IN ('adjust_load', 'soft_return') AND result_status IN ('options_ready', 'no_options', 'review_required')) OR "
            "(mode IN ('adjust_load', 'soft_return') AND result_status IN ('options_ready', 'no_options', 'needs_info'))",
            name="plan_requests_result_status_check",
        ),
        ForeignKeyConstraint(["confirmed_option_id", "id"], ["plan_options.id", "plan_options.request_id"],
                             name="fk_confirmed_option_owner", use_alter=True),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID] = mapped_column(index=True)
    initiated_by: Mapped[UUID]
    mode: Mapped[str]
    context_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    input_versions: Mapped[dict] = mapped_column(JSONB)
    result_status: Mapped[str]
    diagnostics: Mapped[list] = mapped_column(JSONB)
    review_request_id: Mapped[UUID | None] = mapped_column(ForeignKey("plan_review_requests.id"))
    confirmed_option_id: Mapped[UUID | None]
    base_plan_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("plan_versions.id"))
    item_id: Mapped[UUID | None] = mapped_column(ForeignKey("plan_items.id"))
    workout_id: Mapped[UUID | None] = mapped_column(ForeignKey("workout_sessions.id"))
    load_adjustment_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    soft_return_snapshot: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(none_as_null=True), "postgresql"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlanOption(Base):
    __tablename__ = "plan_options"
    __table_args__ = (UniqueConstraint("request_id", "rank"), UniqueConstraint("id", "request_id"))

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    request_id: Mapped[UUID] = mapped_column(ForeignKey("plan_requests.id"))
    rank: Mapped[int]
    template_key: Mapped[str]
    template_level: Mapped[str]
    snapshot: Mapped[list] = mapped_column(JSONB)
    explanation: Mapped[dict] = mapped_column(JSONB)


class ReviewRequest(Base):
    __tablename__ = "plan_review_requests"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID]
    first_request_id: Mapped[UUID] = mapped_column(ForeignKey("plan_requests.id"))
    dedupe_key: Mapped[str] = mapped_column(unique=True)
    status: Mapped[str]
    review_revision: Mapped[int]
    reason_codes: Mapped[list] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewDecision(Base):
    __tablename__ = "plan_review_decisions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    review_request_id: Mapped[UUID] = mapped_column(ForeignKey("plan_review_requests.id"), unique=True)
    reviewer_id: Mapped[UUID]
    exercise_iri: Mapped[str | None]
    outcome: Mapped[str]
    coverage: Mapped[list[str]] = mapped_column(JSONB)
    context_version: Mapped[UUID]
    catalog_version: Mapped[str]
    note: Mapped[str]
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OperationKey(Base):
    __tablename__ = "plan_operation_keys"

    actor_id: Mapped[UUID] = mapped_column(primary_key=True)
    operation_scope: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    payload_fingerprint: Mapped[str]
    result_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Plan(Base):
    __tablename__ = "plans"
    __table_args__ = (
        UniqueConstraint("client_id", name="uq_plan_client"),
        ForeignKeyConstraint(["current_version_id", "id"], ["plan_versions.id", "plan_versions.plan_id"],
                             name="fk_current_version_owner", use_alter=True),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID]
    current_version_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlanVersion(Base):
    __tablename__ = "plan_versions"
    __table_args__ = (
        UniqueConstraint("plan_id", "version_no", name="uq_version_number"),
        UniqueConstraint("source_option_id", name="uq_source_option"),
        UniqueConstraint("id", "plan_id", name="uq_version_owner"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    plan_id: Mapped[UUID] = mapped_column(ForeignKey("plans.id"))
    version_no: Mapped[int]
    previous_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("plan_versions.id"))
    source_option_id: Mapped[UUID] = mapped_column(ForeignKey("plan_options.id"))
    status: Mapped[str]
    input_versions: Mapped[dict] = mapped_column(JSONB)
    paused_reason: Mapped[str | None]
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlanSessionRow(Base):
    __tablename__ = "plan_sessions"
    __table_args__ = (
        UniqueConstraint("plan_version_id", "sequence_no"),
        UniqueConstraint("plan_version_id", "weekday", name="uq_session_weekday"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    plan_version_id: Mapped[UUID] = mapped_column(ForeignKey("plan_versions.id"))
    weekday: Mapped[int]
    sequence_no: Mapped[int]
    overhead_minutes: Mapped[int]
    estimated_total_minutes: Mapped[int]


class PlanItem(Base):
    __tablename__ = "plan_items"
    __table_args__ = (UniqueConstraint("plan_session_id", "position_no", name="uq_position_number"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    plan_session_id: Mapped[UUID] = mapped_column(ForeignKey("plan_sessions.id"))
    position_no: Mapped[int]
    exercise_iri: Mapped[str]
    display_name: Mapped[str | None]
    slot_focus: Mapped[str]
    prescription: Mapped[dict] = mapped_column(JSONB)
    estimated_position_minutes: Mapped[int]
    replaces_item_id: Mapped[UUID | None] = mapped_column(ForeignKey("plan_items.id"))


class PlanExecutionCheck(Base):
    __tablename__ = "plan_execution_checks"

    plan_version_id: Mapped[UUID] = mapped_column(ForeignKey("plan_versions.id"), primary_key=True)
    check_token: Mapped[UUID] = mapped_column(default=uuid4)
    checked_input_versions: Mapped[dict] = mapped_column(JSONB)
    result: Mapped[str]
    reason_codes: Mapped[list] = mapped_column(JSONB)
    estimated_session_minutes: Mapped[list] = mapped_column(JSONB)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
