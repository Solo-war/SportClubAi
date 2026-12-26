import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0009"
down_revision = "0008"

MODE_CONSTRAINT = "ck_plan_request_mode_fields"
STATUS_CONSTRAINT = "plan_requests_result_status_check"

PREVIOUS_MODE_CHECK = (
    "(((mode = 'new_plan' AND base_plan_version_id IS NULL AND item_id IS NULL) OR "
    "(mode = 'replace_item' AND base_plan_version_id IS NOT NULL AND item_id IS NOT NULL)) "
    "AND workout_id IS NULL AND load_adjustment_snapshot IS NULL) OR "
    "(mode = 'adjust_load' AND base_plan_version_id IS NOT NULL AND item_id IS NULL "
    "AND workout_id IS NOT NULL AND load_adjustment_snapshot IS NOT NULL)"
)

NEW_MODE_CHECK = (
    "((((mode = 'new_plan' AND base_plan_version_id IS NULL AND item_id IS NULL) OR "
    "(mode = 'replace_item' AND base_plan_version_id IS NOT NULL AND item_id IS NOT NULL)) "
    "AND workout_id IS NULL AND load_adjustment_snapshot IS NULL AND soft_return_snapshot IS NULL) OR "
    "(mode = 'adjust_load' AND base_plan_version_id IS NOT NULL AND item_id IS NULL "
    "AND workout_id IS NOT NULL AND load_adjustment_snapshot IS NOT NULL AND soft_return_snapshot IS NULL) OR "
    "(mode = 'soft_return' AND base_plan_version_id IS NOT NULL AND item_id IS NULL "
    "AND workout_id IS NULL AND load_adjustment_snapshot IS NULL AND soft_return_snapshot IS NOT NULL))"
)

PREVIOUS_STATUS_CHECK = (
    "(mode <> 'adjust_load' AND result_status IN ('options_ready', 'no_options', 'review_required')) OR "
    "(mode = 'adjust_load' AND result_status IN ('options_ready', 'no_options', 'needs_info'))"
)

NEW_STATUS_CHECK = (
    "(mode NOT IN ('adjust_load', 'soft_return') "
    "AND result_status IN ('options_ready', 'no_options', 'review_required')) OR "
    "(mode IN ('adjust_load', 'soft_return') AND result_status IN ('options_ready', 'no_options', 'needs_info'))"
)


def upgrade():
    col = sa.Column(
        "soft_return_snapshot",
        sa.JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
    )
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("plan_requests") as batch_op:
            batch_op.add_column(col)
            batch_op.drop_constraint(MODE_CONSTRAINT, type_="check")
            batch_op.create_check_constraint(MODE_CONSTRAINT, NEW_MODE_CHECK)
            batch_op.drop_constraint(STATUS_CONSTRAINT, type_="check")
            batch_op.create_check_constraint(STATUS_CONSTRAINT, NEW_STATUS_CHECK)
    else:
        op.add_column("plan_requests", col)
        op.drop_constraint(MODE_CONSTRAINT, "plan_requests", type_="check")
        op.create_check_constraint(MODE_CONSTRAINT, "plan_requests", NEW_MODE_CHECK)
        op.drop_constraint(STATUS_CONSTRAINT, "plan_requests", type_="check")
        op.create_check_constraint(STATUS_CONSTRAINT, "plan_requests", NEW_STATUS_CHECK)


def downgrade():
    has_soft_return = op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM plan_requests WHERE mode = 'soft_return')")
    )
    if has_soft_return:
        raise RuntimeError("Training cannot downgrade to 0008 while soft return requests are stored")
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("plan_requests") as batch_op:
            batch_op.drop_constraint(STATUS_CONSTRAINT, type_="check")
            batch_op.create_check_constraint(STATUS_CONSTRAINT, PREVIOUS_STATUS_CHECK)
            batch_op.drop_constraint(MODE_CONSTRAINT, type_="check")
            batch_op.create_check_constraint(MODE_CONSTRAINT, PREVIOUS_MODE_CHECK)
            batch_op.drop_column("soft_return_snapshot")
    else:
        op.drop_constraint(STATUS_CONSTRAINT, "plan_requests", type_="check")
        op.create_check_constraint(STATUS_CONSTRAINT, "plan_requests", PREVIOUS_STATUS_CHECK)
        op.drop_constraint(MODE_CONSTRAINT, "plan_requests", type_="check")
        op.create_check_constraint(MODE_CONSTRAINT, "plan_requests", PREVIOUS_MODE_CHECK)
        op.drop_column("plan_requests", "soft_return_snapshot")
