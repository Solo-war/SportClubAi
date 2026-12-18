import sqlalchemy as sa
from alembic import op

revision = '0010'
down_revision = '0009'


def upgrade():
    op.create_table('imported_activity',
        sa.Column('client_id', sa.Uuid(), primary_key=True),
        sa.Column('source', sa.String(32), primary_key=True),
        sa.Column('record_type', sa.String(32), primary_key=True),
        sa.Column('source_package', sa.String(256), primary_key=True),
        sa.Column('source_record_id', sa.String(256), primary_key=True),
        sa.Column('consent_version', sa.Uuid(), nullable=False),
        sa.Column('start_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('end_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('source_modified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('exercise_type', sa.Integer(), nullable=True),
        sa.Column('steps', sa.Integer(), nullable=True),
        sa.Column('imported_at', sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT COUNT(*) FROM imported_activity')):
        raise RuntimeError('Imported activity must be retained')
    op.drop_table('imported_activity')
