"""Preserve unknown provenance for existing accounts."""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade():
    op.add_column('clients', sa.Column('data_origin', sa.String(32), nullable=True))


def downgrade():
    op.drop_column('clients', 'data_origin')
