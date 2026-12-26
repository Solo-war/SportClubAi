import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0002"
down_revision = "0001"


def upgrade():
    with op.batch_alter_table("activity_summaries") as batch_op:
        batch_op.add_column(
            sa.Column("current_status", sa.String(20), nullable=False, server_default="active"),
        )
        batch_op.add_column(sa.Column("previous_status", sa.String(20), nullable=True))
        batch_op.add_column(sa.Column("returning_since", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("risk_source", sa.String(40), nullable=True))
        batch_op.add_column(sa.Column("risk_model_version", sa.String(64), nullable=True))
        batch_op.add_column(sa.Column("risk_updated_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_check_constraint(
            "ck_activity_summaries_current_status",
            "current_status IN ('active', 'sleeping')",
        )
        batch_op.create_check_constraint(
            "ck_activity_summaries_previous_status",
            "previous_status IS NULL OR previous_status IN ('active', 'sleeping')",
        )

    op.create_table(
        "risk_updates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("staff_id", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.String(32), nullable=False),
        sa.Column("evidence_key", sa.String(160), nullable=False),
        sa.Column("prior_score", sa.Float(), nullable=True),
        sa.Column("posterior_score", sa.Float(), nullable=False),
        sa.Column("p_e_given_h", sa.Float(), nullable=True),
        sa.Column("p_e_given_not_h", sa.Float(), nullable=True),
        sa.Column("evidence_source", sa.String(160), nullable=False),
        sa.Column("model_version", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "evidence_key", name="uq_risk_updates_client_evidence"),
        sa.CheckConstraint("operation IN ('set_prior', 'bayesian_update')", name="ck_risk_updates_operation"),
    )
    op.create_index("ix_risk_updates_client_id", "risk_updates", ["client_id"])

    json_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "retention_decisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("staff_id", sa.Uuid(), nullable=False),
        sa.Column("weight_profile", sa.String(40), nullable=False),
        sa.Column("weights", json_type, nullable=False),
        sa.Column("available_channels", json_type, nullable=False),
        sa.Column("candidates_snapshot", json_type, nullable=False),
        sa.Column("pareto_ids", json_type, nullable=False),
        sa.Column("ranked_results", json_type, nullable=False),
        sa.Column("recommended_strategy", sa.String(64), nullable=True),
        sa.Column("close_call", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("model_version", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_retention_decisions_client_id", "retention_decisions", ["client_id"])


def downgrade():
    op.drop_index("ix_retention_decisions_client_id", table_name="retention_decisions")
    op.drop_table("retention_decisions")
    op.drop_index("ix_risk_updates_client_id", table_name="risk_updates")
    op.drop_table("risk_updates")
    with op.batch_alter_table("activity_summaries") as batch_op:
        batch_op.drop_constraint("ck_activity_summaries_previous_status", type_="check")
        batch_op.drop_constraint("ck_activity_summaries_current_status", type_="check")
        batch_op.drop_column("risk_updated_at")
        batch_op.drop_column("risk_model_version")
        batch_op.drop_column("risk_source")
        batch_op.drop_column("returning_since")
        batch_op.drop_column("previous_status")
        batch_op.drop_column("current_status")
