from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"


def upgrade():
    op.create_table(
        "staff_client_access",
        sa.Column("staff_id", sa.Uuid(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
    )


def downgrade():
    op.drop_table("staff_client_access")
