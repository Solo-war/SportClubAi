from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.clients.db import Base


class Revision(Base):
    __tablename__ = "questionnaire_revisions"
    __table_args__ = (UniqueConstraint("client_id", "revision_no"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID] = mapped_column(ForeignKey("clients.id"))
    revision_no: Mapped[int]
    state: Mapped[str]
    previous_revision_id: Mapped[UUID | None] = mapped_column(ForeignKey("questionnaire_revisions.id"))
    answers: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Profile(Base):
    __tablename__ = "training_profiles"
    __table_args__ = (UniqueConstraint("questionnaire_revision_id", "profile_rule_version"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID] = mapped_column(ForeignKey("clients.id"))
    questionnaire_revision_id: Mapped[UUID] = mapped_column(ForeignKey("questionnaire_revisions.id"))
    profile_rule_version: Mapped[str]
    training_level: Mapped[str]
    explanation: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Context(Base):
    __tablename__ = "client_plan_context"
    client_id: Mapped[UUID] = mapped_column(ForeignKey("clients.id"), primary_key=True)
    draft_revision_id: Mapped[UUID | None] = mapped_column(ForeignKey("questionnaire_revisions.id"))
    completed_revision_id: Mapped[UUID | None] = mapped_column(ForeignKey("questionnaire_revisions.id"))
    profile_id: Mapped[UUID | None] = mapped_column(ForeignKey("training_profiles.id"))
    context_version: Mapped[UUID] = mapped_column(default=uuid4)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
