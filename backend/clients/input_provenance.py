from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy.orm import Session
from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.clients.db import Base


class InputProvenance(Base):
    """Immutable attribution for a versioned client-reported limitation fact."""

    __tablename__ = "client_input_provenance"
    __table_args__ = (UniqueConstraint("questionnaire_revision_id", "fact_kind"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    questionnaire_revision_id: Mapped[UUID] = mapped_column(
        ForeignKey("questionnaire_revisions.id", ondelete="CASCADE")
    )
    fact_kind: Mapped[str] = mapped_column(String(64))
    fact_key: Mapped[str] = mapped_column(String(128))
    fact_value: Mapped[object] = mapped_column(JSONB())
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("clients.id"))
    actor_role: Mapped[str] = mapped_column(String(32))
    source_type: Mapped[str] = mapped_column(String(32))
    source_record_id: Mapped[str | None] = mapped_column(String(200))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revision: Mapped[int]


def record_client_limitation_declaration(db: Session, client_id: UUID, revision_row) -> None:
    answers = revision_row.answers
    observed_at = revision_row.created_at or datetime.now(timezone.utc)
    source_record_id = str(revision_row.id)
    shared = {
        "client_id": client_id,
        "questionnaire_revision_id": revision_row.id,
        "actor_id": client_id,
        "actor_role": "client",
        "source_type": "self_report",
        "source_record_id": source_record_id,
        "observed_at": observed_at,
        "revision": revision_row.revision_no,
    }
    db.add_all([
        InputProvenance(
            **shared, fact_kind="limitation_state", fact_key="limitations_status",
            fact_value=answers.get("limitations_status") or "unknown",
        ),
        InputProvenance(
            **shared, fact_kind="limitation_iris", fact_key="limitation_iris",
            fact_value=answers.get("limitation_iris") or [],
        ),
    ])
