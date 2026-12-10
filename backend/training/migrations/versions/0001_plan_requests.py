import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None


def created_at():
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade():
    op.create_table(
        "plan_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("initiated_by", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("input_versions", JSONB(), nullable=False),
        sa.Column("result_status", sa.Text(), nullable=False),
        sa.Column("diagnostics", JSONB(), nullable=False),
        sa.Column("review_request_id", sa.Uuid()),
        created_at(),
        sa.CheckConstraint("result_status IN ('options_ready', 'no_options', 'review_required')"),
    )
    op.create_index("ix_plan_requests_client_id", "plan_requests", ["client_id"])
    op.create_table(
        "plan_options",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("request_id", sa.Uuid(), sa.ForeignKey("plan_requests.id"), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("template_key", sa.Text(), nullable=False),
        sa.Column("template_level", sa.Text(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("explanation", JSONB(), nullable=False),
        sa.UniqueConstraint("request_id", "rank"),
    )
    op.create_table(
        "plan_review_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("first_request_id", sa.Uuid(), sa.ForeignKey("plan_requests.id"), nullable=False),
        sa.Column("dedupe_key", sa.Text(), nullable=False, unique=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("review_revision", sa.Integer(), nullable=False),
        sa.Column("reason_codes", JSONB(), nullable=False),
        created_at(),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('open', 'resolved')"),
    )
    op.create_foreign_key("plan_requests_review_fk", "plan_requests", "plan_review_requests",
                          ["review_request_id"], ["id"])
    op.create_table(
        "plan_operation_keys",
        sa.Column("actor_id", sa.Uuid(), primary_key=True),
        sa.Column("operation_scope", sa.Text(), primary_key=True),
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("payload_fingerprint", sa.Text(), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        created_at(),
    )


def downgrade():
    op.drop_table("plan_operation_keys")
    op.drop_constraint("plan_requests_review_fk", "plan_requests", type_="foreignkey")
    op.drop_table("plan_review_requests")
    op.drop_table("plan_options")
    op.drop_table("plan_requests")
