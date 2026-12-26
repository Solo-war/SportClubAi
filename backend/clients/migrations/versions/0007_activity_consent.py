import sqlalchemy as sa
from alembic import op

revision = '0007'
down_revision = '0006'


def upgrade():
    op.create_table('activity_consents',
        sa.Column('client_id', sa.Uuid(), sa.ForeignKey('clients.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('consent_version', sa.Uuid(), nullable=False),
        sa.Column('granted_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT COUNT(*) FROM activity_consents')):
        raise RuntimeError('Activity consent history must be retained')
    op.drop_table('activity_consents')
