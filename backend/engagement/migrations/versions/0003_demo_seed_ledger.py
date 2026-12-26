"""Track verified demo event provenance without altering existing events."""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.create_table(
        "demo_seed_events",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("seed_version", sa.String(32), nullable=False),
    )


def downgrade():
    op.drop_table("demo_seed_events")
