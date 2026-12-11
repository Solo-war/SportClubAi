import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade():
    op.create_table(
        "workout_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("plan_version_id", sa.Uuid(), sa.ForeignKey("plan_versions.id"), nullable=False),
        sa.Column("plan_session_id", sa.Uuid(), sa.ForeignKey("plan_sessions.id"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("rpe", sa.Integer()),
        sa.Column("high_fatigue", sa.Boolean()),
        sa.CheckConstraint("rpe BETWEEN 0 AND 10", name="ck_workout_rpe"),
    )
    op.create_index(
        "ix_workout_sessions_client_started", "workout_sessions", ["client_id", "started_at", "id"],
    )
    op.create_table(
        "exercise_results",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workout_id", sa.Uuid(), sa.ForeignKey("workout_sessions.id"), nullable=False),
        sa.Column("item_id", sa.Uuid(), sa.ForeignKey("plan_items.id"), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("completed_sets", sa.Integer(), nullable=False),
        sa.Column("reps", sa.Integer()),
        sa.Column("duration_seconds", sa.Integer()),
        sa.UniqueConstraint("workout_id", "item_id", name="uq_exercise_result_item"),
        sa.UniqueConstraint("workout_id", "sequence_no", name="uq_exercise_result_sequence"),
        sa.CheckConstraint("completed_sets > 0", name="ck_exercise_result_sets"),
        sa.CheckConstraint(
            "(reps IS NOT NULL AND reps > 0 AND duration_seconds IS NULL) OR "
            "(duration_seconds IS NOT NULL AND duration_seconds > 0 AND reps IS NULL)",
            name="ck_exercise_result_measure",
        ),
    )


def downgrade():
    op.drop_table("exercise_results")
    op.drop_index("ix_workout_sessions_client_started", table_name="workout_sessions")
    op.drop_table("workout_sessions")
