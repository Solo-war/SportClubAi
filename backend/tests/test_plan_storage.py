from backend.tests.publication_helpers import sql
from backend.tests.test_plan_requests import complete, generate


def test_upgrade_preserves_generated_requests(signed_in, fixtures):
    complete(signed_in, fixtures)
    result = generate(signed_in).json()
    assert result["status"] == "options_ready"
    assert result["confirmation"] is None
    tables = sql("select table_name from information_schema.tables where table_schema='public'")
    assert {"plans", "plan_versions", "plan_items", "plan_sessions", "plan_execution_checks"} <= {
        row["table_name"] for row in tables
    }


def test_publication_storage_constraints():
    constraints = sql("""
select conname from pg_constraint where conname in
('uq_plan_client', 'uq_version_number', 'uq_source_option', 'uq_version_owner',
 'fk_current_version_owner', 'fk_confirmed_option_owner', 'uq_session_weekday',
 'uq_position_number')
""")
    assert len(constraints) == 8
