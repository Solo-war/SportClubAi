import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"


def upgrade():
    op.create_table(
        "plans",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("current_version_id", sa.Uuid()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", name="uq_plan_client"),
    )
    op.create_table(
        "plan_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("plans.id"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("previous_version_id", sa.Uuid(), sa.ForeignKey("plan_versions.id")),
        sa.Column("source_option_id", sa.Uuid(), sa.ForeignKey("plan_options.id"), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("input_versions", JSONB(), nullable=False),
        sa.Column("paused_reason", sa.Text()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("plan_id", "version_no", name="uq_version_number"),
        sa.UniqueConstraint("source_option_id", name="uq_source_option"),
        sa.UniqueConstraint("id", "plan_id", name="uq_version_owner"),
        sa.CheckConstraint("status IN ('active', 'paused', 'superseded')"),
        sa.CheckConstraint("version_no > 0"),
    )
    op.create_foreign_key("fk_current_version_owner", "plans", "plan_versions",
                         ["current_version_id", "id"], ["id", "plan_id"])
    op.create_table(
        "plan_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("plan_version_id", sa.Uuid(), sa.ForeignKey("plan_versions.id"), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("overhead_minutes", sa.Integer(), nullable=False),
        sa.Column("estimated_total_minutes", sa.Integer(), nullable=False),
        sa.UniqueConstraint("plan_version_id", "sequence_no"),
        sa.UniqueConstraint("plan_version_id", "weekday", name="uq_session_weekday"),
        sa.CheckConstraint("weekday BETWEEN 1 AND 7 AND overhead_minutes >= 0 AND estimated_total_minutes > 0"),
    )
    op.create_table(
        "plan_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("plan_session_id", sa.Uuid(), sa.ForeignKey("plan_sessions.id"), nullable=False),
        sa.Column("position_no", sa.Integer(), nullable=False),
        sa.Column("exercise_iri", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text()),
        sa.Column("slot_focus", sa.Text(), nullable=False),
        sa.Column("prescription", JSONB(), nullable=False),
        sa.Column("estimated_position_minutes", sa.Integer(), nullable=False),
        sa.Column("replaces_item_id", sa.Uuid(), sa.ForeignKey("plan_items.id")),
        sa.UniqueConstraint("plan_session_id", "position_no", name="uq_position_number"),
        sa.CheckConstraint("position_no > 0 AND estimated_position_minutes > 0"),
    )
    op.create_table(
        "plan_execution_checks",
        sa.Column("plan_version_id", sa.Uuid(), sa.ForeignKey("plan_versions.id"), primary_key=True),
        sa.Column("check_token", sa.Uuid(), nullable=False),
        sa.Column("checked_input_versions", JSONB(), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("reason_codes", JSONB(), nullable=False),
        sa.Column("estimated_session_minutes", JSONB(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("result IN ('passed', 'conflict', 'not_eligible')"),
    )
    op.add_column("plan_requests", sa.Column("confirmed_option_id", sa.Uuid()))
    op.add_column("plan_requests", sa.Column("base_plan_version_id", sa.Uuid(), sa.ForeignKey("plan_versions.id")))
    op.add_column("plan_requests", sa.Column("item_id", sa.Uuid(), sa.ForeignKey("plan_items.id")))
    op.create_unique_constraint("uq_option_request", "plan_options", ["id", "request_id"])
    op.create_foreign_key("fk_confirmed_option_owner", "plan_requests", "plan_options",
                         ["confirmed_option_id", "id"], ["id", "request_id"])


def downgrade():
    op.drop_constraint("fk_confirmed_option_owner", "plan_requests", type_="foreignkey")
    op.drop_constraint("uq_option_request", "plan_options", type_="unique")
    for column in ("item_id", "base_plan_version_id", "confirmed_option_id"):
        op.drop_column("plan_requests", column)
    op.drop_table("plan_execution_checks")
    op.drop_table("plan_items")
    op.drop_table("plan_sessions")
    op.drop_constraint("fk_current_version_owner", "plans", type_="foreignkey")
    op.drop_table("plan_versions")
    op.drop_table("plans")
