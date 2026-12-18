"""Pause campaigns whose original ownership cannot be established."""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade():
    op.add_column("campaigns", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.add_column("campaigns", sa.Column("scope", sa.String(16), nullable=False, server_default="legacy"))
    op.add_column("campaigns", sa.Column("pause_reason", sa.String(64), nullable=True))
    op.execute("UPDATE campaigns SET status='paused', pause_reason='LEGACY_SCOPE_UNASSIGNED'")
    with op.batch_alter_table("campaigns") as batch:
        batch.create_check_constraint(
            "ck_campaigns_scope_owner",
            "(scope = 'legacy' AND owner_id IS NULL AND status = 'paused') "
            "OR (scope IN ('assigned', 'club') AND owner_id IS NOT NULL)",
        )


def downgrade():
    with op.batch_alter_table("campaigns") as batch:
        batch.drop_constraint("ck_campaigns_scope_owner", type_="check")
        batch.drop_column("pause_reason")
        batch.drop_column("scope")
        batch.drop_column("owner_id")
