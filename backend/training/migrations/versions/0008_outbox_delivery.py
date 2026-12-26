import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade():
    op.add_column("outbox_events", sa.Column("delivered_at", sa.DateTime(timezone=True)))
    op.add_column(
        "outbox_events",
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "outbox_events",
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("outbox_events", sa.Column("last_error", sa.Text()))
    op.create_index(
        "ix_outbox_pending",
        "outbox_events",
        ["next_attempt_at", "created_at"],
        postgresql_where=sa.text("delivered_at IS NULL"),
    )


def downgrade():
    op.drop_index("ix_outbox_pending", table_name="outbox_events")
    op.drop_column("outbox_events", "last_error")
    op.drop_column("outbox_events", "next_attempt_at")
    op.drop_column("outbox_events", "attempt_count")
    op.drop_column("outbox_events", "delivered_at")
