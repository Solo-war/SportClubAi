from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.training.models import Base


class WorkoutSession(Base):
    __tablename__ = "workout_sessions"
    __table_args__ = (
        CheckConstraint("rpe BETWEEN 0 AND 10", name="ck_workout_rpe"),
        Index("ix_workout_sessions_client_started", "client_id", "started_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    client_id: Mapped[UUID]
    plan_version_id: Mapped[UUID] = mapped_column(ForeignKey("plan_versions.id"))
    plan_session_id: Mapped[UUID] = mapped_column(ForeignKey("plan_sessions.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    rpe: Mapped[int | None]
    high_fatigue: Mapped[bool | None]


class ExerciseResult(Base):
    __tablename__ = "exercise_results"
    __table_args__ = (
        UniqueConstraint("workout_id", "item_id", name="uq_exercise_result_item"),
        UniqueConstraint("workout_id", "sequence_no", name="uq_exercise_result_sequence"),
        CheckConstraint("completed_sets > 0", name="ck_exercise_result_sets"),
        CheckConstraint(
            "(reps IS NOT NULL AND reps > 0 AND duration_seconds IS NULL) OR "
            "(duration_seconds IS NOT NULL AND duration_seconds > 0 AND reps IS NULL)",
            name="ck_exercise_result_measure",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workout_id: Mapped[UUID] = mapped_column(ForeignKey("workout_sessions.id"))
    item_id: Mapped[UUID] = mapped_column(ForeignKey("plan_items.id"))
    sequence_no: Mapped[int]
    completed_sets: Mapped[int]
    reps: Mapped[int | None]
    duration_seconds: Mapped[int | None]
