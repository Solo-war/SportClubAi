from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "0001"
down_revision = None


def upgrade():
    op.create_table(
        "processed_events",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "activity_summaries",
        sa.Column("client_id", sa.Uuid(), primary_key=True),
        sa.Column("last_visit_id", sa.Uuid(), nullable=False),
        sa.Column("last_visited_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absence_period_key", sa.Text(), nullable=False),
        sa.Column("risk_score", sa.Float(), nullable=True),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_activity_summaries_next_check", "activity_summaries", ["next_check_at"])

    op.create_table(
        "delivery_preferences",
        sa.Column("client_id", sa.Uuid(), primary_key=True),
        sa.Column("inbox_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("email_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("email_address", sa.String(254), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "campaigns",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("absence_days_threshold", sa.Integer(), nullable=False, server_default="14"),
        sa.Column("channels", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("subject_template", sa.String(200), nullable=False),
        sa.Column("body_template", sa.Text(), nullable=False),
        sa.Column("action_path", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("absence_days_threshold >= 1", name="ck_campaigns_threshold_positive"),
        sa.CheckConstraint("status IN ('active', 'paused')", name="ck_campaigns_status"),
    )

    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), sa.ForeignKey("campaigns.id"), nullable=True),
        sa.Column("system_kind", sa.String(40), nullable=True),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("absence_period_key", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("action_path", sa.String(120), nullable=True),
        sa.Column("reason_code", sa.String(64), nullable=False),
        sa.Column("cancel_reason", sa.String(64), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("channel IN ('inbox', 'email')", name="ck_messages_channel"),
        sa.CheckConstraint(
            "status IN ('queued', 'sent', 'cancelled', 'failed', 'uncertain')",
            name="ck_messages_status",
        ),
    )
    op.create_index("ix_messages_client_id", "messages", ["client_id"])
    op.create_index(
        "uq_messages_campaign_logical",
        "messages",
        ["client_id", "campaign_id", "channel", "absence_period_key"],
        unique=True,
        postgresql_where=sa.text("campaign_id IS NOT NULL"),
        sqlite_where=sa.text("campaign_id IS NOT NULL"),
    )
    op.create_index(
        "uq_messages_system_logical",
        "messages",
        ["client_id", "system_kind", "channel", "absence_period_key"],
        unique=True,
        postgresql_where=sa.text("system_kind IS NOT NULL"),
        sqlite_where=sa.text("system_kind IS NOT NULL"),
    )

    op.create_table(
        "delivery_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("message_id", sa.Uuid(), sa.ForeignKey("messages.id"), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("channel IN ('inbox', 'email')", name="ck_delivery_attempts_channel"),
        sa.CheckConstraint("status IN ('succeeded', 'failed', 'uncertain')", name="ck_delivery_attempts_status"),
    )
    op.create_index("ix_delivery_attempts_message_id", "delivery_attempts", ["message_id"])


def downgrade():
    op.drop_index("ix_delivery_attempts_message_id", table_name="delivery_attempts")
    op.drop_table("delivery_attempts")
    op.drop_index("uq_messages_system_logical", table_name="messages")
    op.drop_index("uq_messages_campaign_logical", table_name="messages")
    op.drop_index("ix_messages_client_id", table_name="messages")
    op.drop_table("messages")
    op.drop_table("campaigns")
    op.drop_table("delivery_preferences")
    op.drop_index("ix_activity_summaries_next_check", table_name="activity_summaries")
    op.drop_table("activity_summaries")
    op.drop_table("processed_events")
