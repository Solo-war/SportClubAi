from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class PlanRequest(Base):
    __tablename__ = "plan_requests"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID] = mapped_column(index=True)
    initiated_by: Mapped[UUID]
    mode: Mapped[str]
    input_versions: Mapped[dict] = mapped_column(JSONB)
    result_status: Mapped[str]
    diagnostics: Mapped[list] = mapped_column(JSONB)
    review_request_id: Mapped[UUID | None] = mapped_column(ForeignKey("plan_review_requests.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlanOption(Base):
    __tablename__ = "plan_options"
    __table_args__ = (UniqueConstraint("request_id", "rank"),)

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


class OperationKey(Base):
    __tablename__ = "plan_operation_keys"

    actor_id: Mapped[UUID] = mapped_column(primary_key=True)
    operation_scope: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    payload_fingerprint: Mapped[str]
    result_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
