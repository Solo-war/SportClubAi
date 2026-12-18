"""Account disable state and allowed account roles."""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade():
    op.add_column("clients", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint("ck_clients_role", "clients", "role IN ('client', 'staff', 'admin')")


def downgrade():
    op.drop_constraint("ck_clients_role", "clients", type_="check")
    op.drop_column("clients", "disabled_at")
