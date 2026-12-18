from backend.tests.publication_helpers import confirm, sql
from backend.tests.test_plan_publication import prepared
from backend.tests.test_plan_requests import complete, compose
from backend.tests.test_questionnaire import save

PATH = "/api/v1/plans/current"


def published(client, fixtures):
    response = confirm(client, prepared(client, fixtures))
    assert response.status_code == 201, response.text
    return response.json()


def revalidate(client, version):
    return client.post(PATH + "/revalidate", json={"plan_version_id": version})


def test_s16_changed_context_revalidate(signed_in, fixtures):
    result = published(signed_in, fixtures)
    first = signed_in.get(PATH)
    assert first.status_code == 200
    assert first.json()["current"]["execution_allowed"] is True
    complete(signed_in, fixtures, preferred_session_minutes=30)
    assert signed_in.get(PATH).json()["current"]["blocked_reason"] == "REVALIDATION_REQUIRED"
    checked = revalidate(signed_in, result["plan_version_id"])
    assert checked.status_code == 200, checked.text
    assert checked.json()["result"] == "passed"
    assert signed_in.get(PATH).json()["current"]["execution_allowed"] is True


def test_paused_stays_paused_after_pass(signed_in, fixtures):
    result = published(signed_in, fixtures)
    sql(f"update plan_versions set status='paused', paused_reason='KNOWN_CONTRAINDICATION' where id='{result['plan_version_id']}'")
    check = revalidate(signed_in, result["plan_version_id"])
    assert check.status_code == 200, check.text
    assert check.json()["version_status"] == "paused"
    assert check.json()["execution_allowed"] is False
    assert signed_in.get(PATH).json()["current"]["blocked_reason"] == "PLAN_PAUSED"


def test_revalidation_of_old_version(signed_in, fixtures):
    published(signed_in, fixtures)
    response = revalidate(signed_in, "00000000-0000-0000-0000-000000000001")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "STALE_OPTIONS"


def test_current_empty_or_unavailable(signed_in, fixtures):
    assert signed_in.get(PATH).json() == {"current": None}
    result = published(signed_in, fixtures)
    before = sql(f"select * from plan_execution_checks where plan_version_id='{result['plan_version_id']}'")
    save(signed_in, {"limitations_status": "unknown"}, "draft")
    assert signed_in.get(PATH).json()["current"]["blocked_reason"] == "PROFILE_INCOMPLETE"
    assert revalidate(signed_in, result["plan_version_id"]).status_code == 409
    assert sql(f"select * from plan_execution_checks where plan_version_id='{result['plan_version_id']}'") == before


def test_current_read_is_side_effect_free(signed_in, fixtures):
    result = published(signed_in, fixtures)
    before = sql(f"select * from plan_execution_checks where plan_version_id='{result['plan_version_id']}'")
    compose("stop", "catalog")
    try:
        current = signed_in.get(PATH)
        assert current.status_code == 200, current.text
        assert current.json()["current"]["blocked_reason"] == "CHECK_UNAVAILABLE"
        assert revalidate(signed_in, result["plan_version_id"]).status_code == 503
    finally:
        compose("start", "catalog")
    assert sql(f"select * from plan_execution_checks where plan_version_id='{result['plan_version_id']}'") == before


def test_s17_conflict_pauses_current_version(signed_in, fixtures):
    import copy
    from backend.tests.publication_helpers import replace_catalog

    result = published(signed_in, fixtures)
    iri = "http://www.example.org/sports-club-ai#KneeInjury"
    changed = copy.deepcopy(fixtures)
    changed["synthetic_catalog"]["catalog_version"] = "demo-synthetic-2-with-conflict"
    changed["synthetic_catalog"]["entries"][0]["known_contraindication_iris"] = [iri]
    replace_catalog(changed)
    try:
        complete(signed_in, fixtures, limitations_status="declared", limitation_iris=[iri])
        assert signed_in.get(PATH).json()["current"]["blocked_reason"] == "REVALIDATION_REQUIRED"
        check = revalidate(signed_in, result["plan_version_id"])
        assert check.status_code == 200, check.text
        assert check.json()["result"] == "conflict"
        assert check.json()["version_status"] == "paused"
        assert signed_in.get(PATH).json()["current"]["blocked_reason"] == "PLAN_PAUSED"
    finally:
        replace_catalog(fixtures)


def test_revoked_scope_evidence_blocks_current_plan(signed_in, fixtures):
    import copy
    from backend.tests.publication_helpers import replace_catalog

    result = published(signed_in, fixtures)
    changed = copy.deepcopy(fixtures)
    changed["synthetic_catalog"]["catalog_version"] = "demo-synthetic-2-revoked-evidence"
    changed["synthetic_catalog"]["entries"][0]["evidence"]["state"] = "missing"
    replace_catalog(changed)
    try:
        current = signed_in.get(PATH).json()["current"]
        assert current["execution_allowed"] is False
        assert current["blocked_reason"] == "REVALIDATION_REQUIRED"
        check = revalidate(signed_in, result["plan_version_id"])
        assert check.status_code == 200, check.text
        assert check.json()["result"] == "not_eligible"
        assert check.json()["execution_allowed"] is False
        assert signed_in.get(PATH).json()["current"]["execution_allowed"] is False
    finally:
        replace_catalog(fixtures)


def test_failed_check_never_permits_execution(signed_in, fixtures):
    result = published(signed_in, fixtures)
    complete(signed_in, fixtures, max_session_minutes=20, preferred_session_minutes=None)
    check = revalidate(signed_in, result["plan_version_id"])
    assert check.json()["result"] == "not_eligible"
    assert check.json()["version_status"] == "active"
    assert signed_in.get(PATH).json()["current"]["execution_allowed"] is False


def test_saved_reps_plan_revalidation_required(signed_in, fixtures):
    result = published(signed_in, fixtures)
    version = result["plan_version_id"]
    # Recreate a plan and its previously passed execution check under the old policy.
    sql(f"""update plan_items set prescription=jsonb_build_object('kind', 'reps', 'sets', 5, 'reps', 10, 'rest_seconds', 600)
        where plan_session_id in (select id from plan_sessions where plan_version_id='{version}')""")
    sql(f"""update plan_versions set input_versions=jsonb_set(input_versions,
        '{{evaluation_policy_version}}', '"plan-mvp-2"') where id='{version}'""")
    sql(f"""update plan_execution_checks set checked_input_versions=jsonb_set(checked_input_versions,
        '{{evaluation_policy_version}}', '"plan-mvp-2"') where plan_version_id='{version}'""")

    current = signed_in.get(PATH).json()["current"]
    assert current["blocked_reason"] == "REVALIDATION_REQUIRED"
    assert current["execution_allowed"] is False

    check = revalidate(signed_in, version)
    assert check.status_code == 200, check.text
    assert check.json()["result"] == "not_eligible"
    assert check.json()["reason_codes"] == ["SESSION_TIME_LIMIT_EXCEEDED"]
    assert signed_in.get(PATH).json()["current"]["execution_allowed"] is False
