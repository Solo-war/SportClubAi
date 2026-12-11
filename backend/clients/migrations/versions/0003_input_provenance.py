from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"


def upgrade():
    op.create_table(
        "client_input_provenance",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "questionnaire_revision_id", sa.Uuid(),
            sa.ForeignKey("questionnaire_revisions.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("fact_kind", sa.String(64), nullable=False),
        sa.Column("fact_key", sa.String(128), nullable=False),
        sa.Column("fact_value", JSONB(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("clients.id"), nullable=False),
        sa.Column("actor_role", sa.String(32), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_record_id", sa.String(200)),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.UniqueConstraint("questionnaire_revision_id", "fact_kind"),
        sa.CheckConstraint("actor_role = 'client'"),
        sa.CheckConstraint("source_type = 'self_report'"),
        sa.CheckConstraint("actor_id = client_id"),
        sa.CheckConstraint("revision > 0"),
    )
    op.create_index("ix_client_input_provenance_client_revision", "client_input_provenance", ["client_id", "revision"])
    op.execute("""
        INSERT INTO client_input_provenance
            (id, client_id, questionnaire_revision_id, fact_kind, fact_key, fact_value,
             actor_id, actor_role, source_type, source_record_id, observed_at, revision)
        SELECT gen_random_uuid(), client_id, id, 'limitation_state', 'limitations_status',
               COALESCE(NULLIF(answers -> 'limitations_status', 'null'::jsonb), '"unknown"'::jsonb),
               client_id, 'client', 'self_report', id::text, created_at, revision_no
        FROM questionnaire_revisions
        UNION ALL
        SELECT gen_random_uuid(), client_id, id, 'limitation_iris', 'limitation_iris',
               COALESCE(NULLIF(answers -> 'limitation_iris', 'null'::jsonb), '[]'::jsonb),
               client_id, 'client', 'self_report', id::text, created_at, revision_no
        FROM questionnaire_revisions
    """)
    op.execute("""
        CREATE FUNCTION prevent_client_input_provenance_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'client_input_provenance rows are immutable';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER client_input_provenance_immutable
        BEFORE UPDATE OR DELETE ON client_input_provenance
        FOR EACH ROW EXECUTE FUNCTION prevent_client_input_provenance_mutation()
    """)


def downgrade():
    op.execute("DROP TRIGGER client_input_provenance_immutable ON client_input_provenance")
    op.execute("DROP FUNCTION prevent_client_input_provenance_mutation()")
    op.drop_index("ix_client_input_provenance_client_revision", table_name="client_input_provenance")
    op.drop_table("client_input_provenance")
