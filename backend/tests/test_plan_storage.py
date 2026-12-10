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


def test_constraints_reject_cross_owner_and_duplicates(signed_in, fixtures):
    import subprocess
    import pytest
    from backend.tests.publication_helpers import confirm
    complete(signed_in, fixtures)
    first = generate(signed_in).json()
    second = generate(signed_in, "another").json()
    publication = confirm(signed_in, first).json()
    plan_id = publication["plan_id"]
    version_id = publication["plan_version_id"]
    actor = sql(f"select client_id from plans where id='{plan_id}'")[0]["client_id"]
    invalid_queries = [
        f"insert into plans (id,client_id) values (gen_random_uuid(),'{actor}')",
        f"insert into plans (id,client_id,current_version_id) values (gen_random_uuid(),gen_random_uuid(),'{version_id}')",
        f"update plan_requests set confirmed_option_id='{second['options'][0]['option_id']}' where id='{first['request_id']}'",
        f"""insert into plan_versions (id,plan_id,version_no,source_option_id,status,input_versions)
            select gen_random_uuid(),plan_id,2,source_option_id,status,input_versions
            from plan_versions where id='{version_id}'""",
        f"""insert into plan_sessions(id,plan_version_id,weekday,sequence_no,overhead_minutes,estimated_total_minutes)
            select gen_random_uuid(),plan_version_id,weekday,99,overhead_minutes,estimated_total_minutes
            from plan_sessions where plan_version_id='{version_id}' limit 1""",
        f"""insert into plan_items(id,plan_session_id,position_no,exercise_iri,slot_focus,prescription,estimated_position_minutes)
            select gen_random_uuid(),plan_session_id,position_no,exercise_iri,slot_focus,prescription,estimated_position_minutes
            from plan_items where plan_session_id in
                (select id from plan_sessions where plan_version_id='{version_id}') limit 1""",
    ]
    for query in invalid_queries:
        with pytest.raises(subprocess.CalledProcessError):
            sql(query)
