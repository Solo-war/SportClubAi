import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0007"
down_revision = "0006"

MODE_CONSTRAINT = "ck_plan_request_mode_fields"
STATUS_CONSTRAINT = "plan_requests_result_status_check"
LEGACY_MODES = (
    "(mode = 'new_plan' AND base_plan_version_id IS NULL AND item_id IS NULL) OR "
    "(mode = 'replace_item' AND base_plan_version_id IS NOT NULL AND item_id IS NOT NULL)"
)
LEGACY_STATUS = "result_status IN ('options_ready', 'no_options', 'review_required')"


def upgrade():
    op.add_column("plan_requests", sa.Column("workout_id", sa.Uuid(), sa.ForeignKey("workout_sessions.id")))
    op.add_column("plan_requests", sa.Column("load_adjustment_snapshot", JSONB()))
    op.drop_constraint(MODE_CONSTRAINT, "plan_requests", type_="check")
    op.create_check_constraint(
        MODE_CONSTRAINT, "plan_requests",
        f"(({LEGACY_MODES}) AND workout_id IS NULL AND load_adjustment_snapshot IS NULL) OR "
        "(mode = 'adjust_load' AND base_plan_version_id IS NOT NULL AND item_id IS NULL "
        "AND workout_id IS NOT NULL AND load_adjustment_snapshot IS NOT NULL)",
    )
    op.drop_constraint(STATUS_CONSTRAINT, "plan_requests", type_="check")
    op.create_check_constraint(
        STATUS_CONSTRAINT, "plan_requests",
        f"(mode <> 'adjust_load' AND {LEGACY_STATUS}) OR "
        "(mode = 'adjust_load' AND result_status IN ('options_ready', 'no_options', 'needs_info'))",
    )


def downgrade():
    old_schema_cannot_store_requests = op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM plan_requests WHERE mode = 'adjust_load')"
    ))
    if old_schema_cannot_store_requests:
        raise RuntimeError("Training cannot downgrade to 0006 while load adjustment requests are stored")
    op.drop_constraint(STATUS_CONSTRAINT, "plan_requests", type_="check")
    op.create_check_constraint(STATUS_CONSTRAINT, "plan_requests", LEGACY_STATUS)
    op.drop_constraint(MODE_CONSTRAINT, "plan_requests", type_="check")
    op.create_check_constraint(MODE_CONSTRAINT, "plan_requests", LEGACY_MODES)
    op.drop_column("plan_requests", "load_adjustment_snapshot")
    op.drop_column("plan_requests", "workout_id")
