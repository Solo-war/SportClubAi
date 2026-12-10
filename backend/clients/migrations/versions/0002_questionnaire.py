from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"


def upgrade():
    op.create_table(
        "questionnaire_revisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id"), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("previous_revision_id", sa.Uuid(), sa.ForeignKey("questionnaire_revisions.id")),
        sa.Column("answers", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("client_id", "revision_no"),
        sa.CheckConstraint("state IN ('draft', 'completed', 'discarded')"),
    )
    op.create_table(
        "training_profiles",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id"), nullable=False),
        sa.Column("questionnaire_revision_id", sa.Uuid(), sa.ForeignKey("questionnaire_revisions.id"), nullable=False),
        sa.Column("profile_rule_version", sa.String(), nullable=False),
        sa.Column("training_level", sa.String(), nullable=False),
        sa.Column("explanation", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("questionnaire_revision_id", "profile_rule_version"),
    )
    op.create_table(
        "client_plan_context",
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id"), primary_key=True),
        sa.Column("draft_revision_id", sa.Uuid(), sa.ForeignKey("questionnaire_revisions.id")),
        sa.Column("completed_revision_id", sa.Uuid(), sa.ForeignKey("questionnaire_revisions.id")),
        sa.Column("profile_id", sa.Uuid(), sa.ForeignKey("training_profiles.id")),
        sa.Column("context_version", sa.Uuid(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("client_plan_context")
    op.drop_table("training_profiles")
    op.drop_table("questionnaire_revisions")
