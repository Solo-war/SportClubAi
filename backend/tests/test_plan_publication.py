from concurrent.futures import ThreadPoolExecutor

import httpx

from backend.tests.publication_helpers import confirm, sql
from backend.tests.test_plan_requests import complete, compose, generate


def prepared(client, fixtures):
    complete(client, fixtures)
    result = generate(client)
    assert result.status_code == 201, result.text
    return result.json()


def counts(plan_id):
    return sql(f"""select count(*) as versions from plan_versions where plan_id='{plan_id}'""")[0]["versions"]


def test_s09_publish_replay_and_second_option(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    first = confirm(signed_in, result)
    assert first.status_code == 201, first.text
    assert first.json()["version_status"] == "active"
    replay = confirm(signed_in, result)
    assert replay.status_code == 200
    assert replay.json() == first.json()
    assert confirm(signed_in, result, key="new-key").json() == first.json()
    wrong = confirm(signed_in, result, 1, "other")
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "REQUEST_ALREADY_CONFIRMED"
    assert counts(first.json()["plan_id"]) == 1
    fetched = signed_in.get(f"/api/v1/plans/requests/{result['request_id']}").json()
    assert fetched["confirmation"]["plan_version_id"] == first.json()["plan_version_id"]


def test_s08_stale_context(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    complete(signed_in, fixtures, preferred_session_minutes=30)
    failed = confirm(signed_in, result)
    assert failed.status_code == 409
    assert failed.json()["error"]["code"] == "STALE_OPTIONS"


def test_replay_precedes_dependencies(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    published = confirm(signed_in, result).json()
    complete(signed_in, fixtures, preferred_session_minutes=30)
    compose("stop", "catalog")
    try:
        assert confirm(signed_in, result).json() == published
        assert confirm(signed_in, result, key="another").json() == published
    finally:
        compose("start", "catalog")
    sql(f"update plan_versions set status='paused', paused_reason='KNOWN_CONTRAINDICATION' where id='{published['plan_version_id']}'")
    assert confirm(signed_in, result).json()["version_status"] == "paused"


def test_s14_same_request_race(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda i: confirm(signed_in, result, i, f"race-{i}"), [0, 1]))
    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    loser = next(r for r in responses if r.status_code == 409)
    assert loser.json()["error"]["code"] == "REQUEST_ALREADY_CONFIRMED"
    winner = next(r for r in responses if r.status_code == 201)
    assert counts(winner.json()["plan_id"]) == 1


def test_s20_different_request_race(signed_in, fixtures):
    a = prepared(signed_in, fixtures)
    b = generate(signed_in, "second").json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda r: confirm(signed_in, r, key=r["request_id"]), [a, b]))
    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    assert next(r for r in responses if r.status_code == 409).json()["error"]["code"] == "PLAN_ALREADY_EXISTS"


def test_generation_after_publication(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    assert confirm(signed_in, result).status_code == 201
    assert generate(signed_in).status_code == 200
    blocked = generate(signed_in, "fresh")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "PLAN_ALREADY_EXISTS"


def test_s11_foreign_confirmation(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    with httpx.Client(base_url=signed_in.base_url) as other:
        assert confirm(other, result).status_code == 401
    second = generate(signed_in, "second").json()
    mismatch = signed_in.post(
        f"/api/v1/plans/requests/{result['request_id']}/confirm",
        json={"option_id": second["options"][0]["option_id"]},
        headers={"Idempotency-Key": "mismatch"},
    )
    assert mismatch.status_code == 404


def test_confirmation_key_bound_to_request_and_option(signed_in, fixtures):
    a = prepared(signed_in, fixtures)
    b = generate(signed_in, "second").json()
    assert confirm(signed_in, a).status_code == 201
    failed = confirm(signed_in, b)
    assert failed.status_code == 409
    assert failed.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_catalog_changed_before_publication(signed_in, fixtures):
    import copy
    from backend.tests.publication_helpers import replace_catalog

    result = prepared(signed_in, fixtures)
    changed = copy.deepcopy(fixtures)
    changed["synthetic_catalog"]["catalog_version"] = "changed-before-confirm"
    replace_catalog(changed)
    try:
        response = confirm(signed_in, result)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "STALE_OPTIONS"
    finally:
        replace_catalog(fixtures)


def test_foreign_authenticated_client_gets_404(signed_in, fixtures):
    import os
    result = prepared(signed_in, fixtures)
    username = "other-confirm-" + result["request_id"]
    compose("exec", "-T", "-e", "DEMO_PASSWORD", "-e", f"DEMO_USERNAME={username}",
            "clients", "python", "-m", "backend.clients.seed")
    with httpx.Client(base_url=signed_in.base_url) as other:
        assert other.post("/api/v1/auth/login", json={"username": username, "password": os.environ["DEMO_PASSWORD"]}).status_code == 200
        assert confirm(other, result).status_code == 404
        assert other.get(f"/api/v1/plans/requests/{result['request_id']}").status_code == 404


def test_incomplete_profile_and_catalog_outage_do_not_publish(signed_in, fixtures):
    from backend.tests.test_questionnaire import save

    result = prepared(signed_in, fixtures)
    compose("stop", "catalog")
    try:
        failure = confirm(signed_in, result)
        assert failure.status_code == 503
    finally:
        compose("start", "catalog")
    save(signed_in, {"limitations_status": "unknown"}, "draft")
    assert confirm(signed_in, result).json()["error"]["code"] == "STALE_OPTIONS"


def test_confirmation_rejects_missing_key_and_invalid_body(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    path = f"/api/v1/plans/requests/{result['request_id']}/confirm"
    missing = signed_in.post(path, json={"option_id": result["options"][0]["option_id"]})
    assert missing.status_code == 422
    invalid = signed_in.post(path, json={"option_id": "invalid"}, headers={"Idempotency-Key": "x"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "INVALID_INPUT"
