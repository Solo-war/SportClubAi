import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"


def upgrade():
    op.add_column("plan_requests", sa.Column("context_snapshot", JSONB()))
    op.create_check_constraint(
        "ck_plan_request_mode_fields", "plan_requests",
        "(mode = 'new_plan' AND base_plan_version_id IS NULL AND item_id IS NULL) OR "
        "(mode = 'replace_item' AND base_plan_version_id IS NOT NULL AND item_id IS NOT NULL)",
    )


def downgrade():
    op.drop_constraint("ck_plan_request_mode_fields", "plan_requests", type_="check")
    op.drop_column("plan_requests", "context_snapshot")
