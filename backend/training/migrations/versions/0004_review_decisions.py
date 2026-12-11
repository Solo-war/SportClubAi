import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"


def upgrade():
    op.create_table(
        "plan_review_decisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("review_request_id", sa.Uuid(), sa.ForeignKey("plan_review_requests.id"), nullable=False, unique=True),
        sa.Column("reviewer_id", sa.Uuid(), nullable=False),
        sa.Column("exercise_iri", sa.Text()),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("coverage", JSONB(), nullable=False),
        sa.Column("context_version", sa.Uuid(), nullable=False),
        sa.Column("catalog_version", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "(outcome = 'candidate_evidence_confirmed' AND exercise_iri IS NOT NULL AND jsonb_array_length(coverage) > 0) OR "
            "(outcome = 'changes_required' AND exercise_iri IS NULL AND jsonb_array_length(coverage) = 0)",
            name="ck_plan_review_decision_scope",
        ),
    )
    op.create_index(
        "ix_plan_review_decisions_evidence", "plan_review_decisions",
        ["context_version", "catalog_version", "exercise_iri"],
        postgresql_where=sa.text("outcome = 'candidate_evidence_confirmed'"),
    )
    op.create_index(
        "ix_plan_review_requests_queue", "plan_review_requests", ["client_id", "status", "created_at", "id"],
    )


def downgrade():
    op.drop_index("ix_plan_review_requests_queue", table_name="plan_review_requests")
    op.drop_table("plan_review_decisions")
