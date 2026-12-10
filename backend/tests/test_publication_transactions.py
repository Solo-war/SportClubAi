from backend.tests.publication_helpers import sql
from backend.tests.test_plan_requests import compose
from backend.tests.test_plan_publication import prepared
from backend.tests.test_current_plan import published


def test_partial_publication_rolls_back(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    script = """
import sys
from unittest.mock import patch
from uuid import UUID
from starlette.testclient import TestClient
from backend.common import ApiError
from backend.training import publication
from backend.training.clients import check_session
from backend.training.db import Session
from backend.training.models import PlanRequest
from backend.training.main import app
with Session() as db:
    actor = db.get(PlanRequest, UUID(sys.argv[1])).client_id
app.dependency_overrides[check_session] = lambda: actor
original = publication.persist_version
def fail_after_rows(*args):
    original(*args)
    raise ApiError(503, "CHECK_UNAVAILABLE", "Injected failure before commit")
with patch.object(publication, "persist_version", fail_after_rows), TestClient(app) as client:
    r = client.post("/api/v1/plans/requests/" + sys.argv[1] + "/confirm",
        json={"option_id": sys.argv[2]}, headers={"Idempotency-Key": "failed-attempt"})
    assert r.status_code == 503, r.text
"""
    compose("exec", "-T", "training", "python", "-c", script,
            result["request_id"], result["options"][0]["option_id"])
    actor = sql(f"select client_id from plan_requests where id='{result['request_id']}'")[0]["client_id"]
    assert sql(f"select count(*) as count from plans where client_id='{actor}'")[0]["count"] == 0
    assert sql(f"select count(*) as count from plan_operation_keys where actor_id='{actor}' and operation_scope='confirm'")[0]["count"] == 0


def test_late_check_cannot_overwrite_newer_check(signed_in, fixtures):
    result = published(signed_in, fixtures)
    script = """
import sys
from uuid import UUID, uuid4
from unittest.mock import patch
from starlette.testclient import TestClient
from backend.training import current_plan
from backend.training.clients import check_session
from backend.training.db import Session
from backend.training.models import Plan, PlanExecutionCheck
from backend.training.main import app
version_id = UUID(sys.argv[1])
with Session() as db:
    actor = db.get(Plan, UUID(sys.argv[2])).client_id
app.dependency_overrides[check_session] = lambda: actor
original = current_plan.load_validation_inputs
newer_token = uuid4()
def changed_check(*args):
    inputs = original(*args)
    with Session() as db:
        row = db.get(PlanExecutionCheck, version_id)
        row.check_token = newer_token
        db.commit()
    return inputs
with patch.object(current_plan, "load_validation_inputs", changed_check), TestClient(app) as client:
    r = client.post("/api/v1/plans/current/revalidate", json={"plan_version_id": str(version_id)})
    assert r.status_code == 409, r.text
with Session() as db:
    assert db.get(PlanExecutionCheck, version_id).check_token == newer_token
"""
    compose("exec", "-T", "training", "python", "-c", script, result["plan_version_id"], result["plan_id"])


def test_generation_rechecks_plan_under_client_lock(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    script = """
import sys
from unittest.mock import patch
from uuid import UUID
from starlette.testclient import TestClient
from backend.training import plan_requests
from backend.training.clients import check_session
from backend.training.db import Session
from backend.training.models import PlanRequest
from backend.training.main import app
with Session() as db:
    actor = db.get(PlanRequest, UUID(sys.argv[1])).client_id
app.dependency_overrides[check_session] = lambda: actor
original = plan_requests.inputs
with TestClient(app) as client:
    def publish_during_calculation(*args):
        inputs = original(*args)
        published = client.post("/api/v1/plans/requests/" + sys.argv[1] + "/confirm",
            json={"option_id": sys.argv[2]}, headers={"Idempotency-Key": "concurrent-confirm"})
        assert published.status_code == 201, published.text
        return inputs
    with patch.object(plan_requests, "inputs", publish_during_calculation):
        r = client.post("/api/v1/plans/requests", json={"mode": "new_plan"},
                        headers={"Idempotency-Key": "new-during-publish"})
        assert r.status_code == 409, r.text
        assert r.json()["error"]["code"] == "PLAN_ALREADY_EXISTS"
"""
    compose("exec", "-T", "training", "python", "-c", script,
            result["request_id"], result["options"][0]["option_id"])


def test_same_option_replay_wins_over_interleaved_publication(signed_in, fixtures):
    result = prepared(signed_in, fixtures)
    script = """
import sys
from unittest.mock import patch
from uuid import UUID
from starlette.testclient import TestClient
from backend.common import ApiError
from backend.training import publication
from backend.training.clients import check_session
from backend.training.db import Session
from backend.training.models import PlanRequest
from backend.training.main import app
with Session() as db:
    actor = db.get(PlanRequest, UUID(sys.argv[1])).client_id
app.dependency_overrides[check_session] = lambda: actor
original = publication.load_validation_inputs
with TestClient(app) as client:
    path = "/api/v1/plans/requests/" + sys.argv[1] + "/confirm"
    body = {"option_id": sys.argv[2]}
    winner = None
    def concurrent_winner(*args):
        global winner
        with patch.object(publication, "load_validation_inputs", original):
            winner = client.post(path, json=body, headers={"Idempotency-Key": "winner"})
        assert winner.status_code == 201, winner.text
        raise ApiError(503, "CATALOG_UNAVAILABLE", "Dependency failed after concurrent commit")
    with patch.object(publication, "load_validation_inputs", concurrent_winner):
        response = client.post(path, json=body, headers={"Idempotency-Key": "loser"})
        assert response.status_code == 200, response.text
        assert response.json() == winner.json()
"""
    compose("exec", "-T", "training", "python", "-c", script,
            result["request_id"], result["options"][0]["option_id"])
