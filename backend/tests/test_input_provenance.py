import json
import os

import httpx

from backend.tests.test_plan_requests import compose
from backend.tests.test_questionnaire import PATH, save


def provenance_for(username):
    script = """
import json, sys
from sqlalchemy import select
from backend.clients.auth import Client
from backend.clients.db import Session
from backend.clients.input_provenance import InputProvenance
with Session() as db:
    client = db.scalar(select(Client).where(Client.username == sys.argv[1]))
    rows = db.scalars(select(InputProvenance).where(InputProvenance.client_id == client.id)
                      .order_by(InputProvenance.revision, InputProvenance.fact_kind, InputProvenance.fact_key))
    print(json.dumps([{
        "fact_kind": row.fact_kind, "fact_key": row.fact_key, "fact_value": row.fact_value,
        "actor_id": str(row.actor_id), "actor_role": row.actor_role, "source_type": row.source_type,
        "source_record_id": str(row.source_record_id), "observed_at": row.observed_at.isoformat(),
        "recorded_at": row.recorded_at.isoformat(), "revision": row.revision,
        "questionnaire_revision_id": str(row.questionnaire_revision_id),
    } for row in rows]))
"""
    return json.loads(compose("exec", "-T", "clients", "python", "-c", script, username).stdout)


def test_client_declaration_provenance(signed_in, fixtures, account):
    result = save(signed_in, fixtures["clients"]["demo_client"]["answers"])
    assert result.status_code == 200

    rows = provenance_for(account["username"])

    assert len(rows) == 2
    by_kind = {row["fact_kind"]: row for row in rows}
    assert set(by_kind) == {"limitation_state", "limitation_iris"}
    assert by_kind["limitation_state"]["fact_key"] == "limitations_status"
    assert by_kind["limitation_state"]["fact_value"] == "none_confirmed"
    assert by_kind["limitation_iris"]["fact_key"] == "limitation_iris"
    assert by_kind["limitation_iris"]["fact_value"] == []
    for declaration in rows:
        assert declaration["actor_id"]
        assert declaration["actor_role"] == "client"
        assert declaration["source_type"] == "self_report"
        assert declaration["source_record_id"] == result.json()["revision_id"]
        assert declaration["questionnaire_revision_id"] == result.json()["revision_id"]
        assert declaration["revision"] == 1
        assert declaration["observed_at"] and declaration["recorded_at"]


def test_declaration_changes_context_and_adds_new_provenance_revision(signed_in, fixtures, account):
    first = save(signed_in, fixtures["clients"]["demo_client"]["answers"]).json()
    limitation = "http://www.example.org/sports-club-ai#KneeInjury"
    second_response = save(
        signed_in,
        fixtures["clients"]["demo_client"]["answers"]
        | {"limitations_status": "declared", "limitation_iris": [limitation]},
        revision=first["revision_id"],
    )
    assert second_response.status_code == 200, second_response.text
    second = second_response.json()

    assert second["context_version"] != first["context_version"]
    assert second["profile"]["answers"]["limitation_iris"] == [limitation]
    rows = provenance_for(account["username"])
    assert [row["revision"] for row in rows] == [1, 1, 2, 2]
    second_revision = {row["fact_kind"]: row for row in rows if row["revision"] == 2}
    assert second_revision["limitation_state"]["fact_value"] == "declared"
    assert second_revision["limitation_iris"]["fact_value"] == [limitation]
    assert all(row["actor_role"] == "client" and row["source_type"] == "self_report" for row in rows)


def test_activity_and_trainer_attestation_fields_are_rejected(signed_in, fixtures):
    answers = fixtures["clients"]["demo_client"]["answers"]

    activity = save(signed_in, answers | {"activity_observations": [{"steps": 1000}]})
    attestation = save(signed_in, answers | {"actor_role": "trainer", "trainer_decision": "approved"})

    assert activity.status_code == 422
    assert attestation.status_code == 422
    assert signed_in.get(PATH).json()["status"] == "missing"


def test_unanswered_draft_has_unknown_provenance(signed_in, account):
    response = save(signed_in, {"limitations_status": None}, mode="draft")
    assert response.status_code == 200
    rows = provenance_for(account["username"])
    state = next(row for row in rows if row["fact_kind"] == "limitation_state")
    assert state["fact_value"] == "unknown"
    assert response.json()["readiness"] == "incomplete"


def test_no_cross_client_write(signed_in, fixtures, account):
    owner_revision = save(signed_in, fixtures["clients"]["demo_client"]["answers"]).json()["revision_id"]
    other_username = f"other-{account['username']}"
    compose(
        "exec", "-T", "-e", "DEMO_PASSWORD", "-e", f"DEMO_USERNAME={other_username}",
        "clients", "python", "-m", "backend.clients.seed",
    )

    with httpx.Client(base_url=str(signed_in.base_url)) as other:
        login = other.post("/api/v1/auth/login", json={
            "username": other_username, "password": os.environ["DEMO_PASSWORD"],
        })
        assert login.status_code == 200
        response = other.put(PATH, json={
            "answers": fixtures["clients"]["demo_client"]["answers"],
            "save_as": "complete", "expected_revision_id": owner_revision,
        })
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "QUESTIONNAIRE_REVISION_MISMATCH"
        assert other.get(PATH).json()["status"] == "missing"

    assert provenance_for(other_username) == []
