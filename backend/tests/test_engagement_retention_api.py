from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

from backend.common import COOKIE
from backend.engagement import db as engagement_db
from backend.engagement.clock import ensure_utc, make_period_key
from backend.engagement.main import app as engagement_app
from backend.engagement.models import (
    ActivitySummary,
    DeliveryPreference,
    RetentionDecision,
    RiskUpdate,
)


@pytest.fixture
def retention_api_client(monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Asia/Novosibirsk")
    monkeypatch.setenv("CLIENTS_URL", "http://clients.internal")
    monkeypatch.setenv("SERVICE_KEY", "test-service-key")

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    engagement_db.Base.metadata.create_all(engine)
    session_factory = engagement_db.sessionmaker(engine, expire_on_commit=False)

    sessions: dict[str, tuple[UUID, str]] = {}
    staff_assignments: dict[UUID, list[UUID]] = {}
    staff_labels: dict[UUID, dict[str, str]] = {}

    def _mock_clients_get(url, headers=None, cookies=None, timeout=None):
        assert headers == {"X-Service-Key": "test-service-key"}
        token = (cookies or {}).get(COOKIE)
        if not token or token not in sessions:
            return httpx.Response(401, json={"error": "unauthenticated"}, request=httpx.Request("GET", url))
        actor_id, role = sessions[token]
        if url == "http://clients.internal/internal/v1/auth/session":
            return httpx.Response(
                200,
                json={"client_id": str(actor_id), "role": role},
                request=httpx.Request("GET", url),
            )
        if url == "http://clients.internal/internal/v1/auth/staff/clients":
            if role != "staff":
                return httpx.Response(403, json={"error": "forbidden"}, request=httpx.Request("GET", url))
            return httpx.Response(
                200,
                json={"client_ids": [str(cid) for cid in staff_assignments.get(actor_id, [])]}
                | ({"client_labels": staff_labels[actor_id]} if actor_id in staff_labels else {}),
                request=httpx.Request("GET", url),
            )
        raise AssertionError(f"Unexpected Clients URL: {url}")

    monkeypatch.setattr("backend.auth_client.httpx.get", _mock_clients_get)

    def _override_db():
        with session_factory() as session:
            yield session

    engagement_app.dependency_overrides[engagement_db.database] = _override_db
    client = TestClient(engagement_app)

    def _as_actor(actor_id: UUID, role: str = "staff", assigned_clients: list[UUID] | None = None,
                  labels: dict[str, str] | None = None) -> dict[str, str]:
        token = f"tok-{uuid4()}"
        sessions[token] = (actor_id, role)
        if role == "staff":
            staff_assignments[actor_id] = list(assigned_clients or [])
            if labels is not None:
                staff_labels[actor_id] = labels
        return {"Cookie": f"{COOKIE}={token}"}

    try:
        yield client, session_factory, _as_actor
    finally:
        engagement_app.dependency_overrides.clear()
        engine.dispose()


def test_retention_endpoints_enforce_staff_role_and_assignment_scoping(retention_api_client):
    client, session_factory, as_actor = retention_api_client
    client_active = uuid4()
    client_sleeping = uuid4()
    client_returning = uuid4()
    client_no_visits = uuid4()
    client_unassigned = uuid4()

    staff_id = uuid4()
    staff_a_headers = as_actor(
        staff_id,
        role="staff",
        assigned_clients=[client_active, client_sleeping, client_returning, client_no_visits],
    )
    staff_b_headers = as_actor(uuid4(), role="staff", assigned_clients=[])
    client_headers = as_actor(client_active, role="client")

    now_utc = datetime.now(timezone.utc)
    visit_3d = now_utc - timedelta(days=3)
    visit_15d = now_utc - timedelta(days=15)
    visit_1d = now_utc - timedelta(days=1)

    with session_factory() as db:
        db.add_all(
            [
                ActivitySummary(
                    client_id=client_active,
                    last_visit_id=uuid4(),
                    last_visited_at=visit_3d,
                    absence_period_key=make_period_key(visit_3d, uuid4()),
                    risk_score=0.30,
                    risk_source="manual_staff",
                    risk_model_version="manual_prior_v1",
                    risk_updated_at=now_utc - timedelta(hours=2),
                    next_check_at=now_utc + timedelta(days=1),
                    current_status="active",
                    previous_status=None,
                    returning_since=None,
                ),
                ActivitySummary(
                    client_id=client_sleeping,
                    last_visit_id=uuid4(),
                    last_visited_at=visit_15d,
                    absence_period_key=make_period_key(visit_15d, uuid4()),
                    risk_score=0.85,
                    risk_source="manual_staff",
                    risk_model_version="manual_prior_v1",
                    risk_updated_at=now_utc - timedelta(days=1),
                    next_check_at=now_utc,
                    current_status="sleeping",
                    previous_status="active",
                    returning_since=None,
                ),
                ActivitySummary(
                    client_id=client_returning,
                    last_visit_id=uuid4(),
                    last_visited_at=visit_1d,
                    absence_period_key=make_period_key(visit_1d, uuid4()),
                    risk_score=0.55,
                    risk_source="return_visit_confirmed",
                    risk_model_version="bayes_v1_reference",
                    risk_updated_at=now_utc - timedelta(hours=1),
                    next_check_at=now_utc + timedelta(days=1),
                    current_status="active",
                    previous_status="sleeping",
                    returning_since=visit_1d,
                ),
                ActivitySummary(
                    client_id=client_unassigned,
                    last_visit_id=uuid4(),
                    last_visited_at=visit_15d,
                    absence_period_key=make_period_key(visit_15d, uuid4()),
                    risk_score=0.90,
                    next_check_at=now_utc,
                    current_status="sleeping",
                    previous_status="active",
                    returning_since=None,
                ),
                DeliveryPreference(
                    client_id=client_active,
                    inbox_enabled=True,
                    email_enabled=True,
                    email_address="active@example.test",
                ),
                DeliveryPreference(
                    client_id=client_no_visits,
                    inbox_enabled=False,
                    email_enabled=True,
                    email_address="novisit@example.test",
                ),
                RetentionDecision(
                    id=uuid4(),
                    client_id=client_unassigned,
                    staff_id=uuid4(),
                    weight_profile="balanced",
                    weights={"c1_effect": 0.4, "c2_profile_fit": 0.25, "c3_cost_efficiency": 0.2, "c4_low_annoyance": 0.15},
                    available_channels=["inbox"],
                    candidates_snapshot=[],
                    pareto_ids=[],
                    ranked_results=[],
                    recommended_strategy=None,
                    close_call=False,
                    model_version="retention_dss_v1",
                    created_at=now_utc,
                ),
            ]
        )
        db.commit()

    protected_requests = [
        ("GET", "/api/v1/staff/engagement/clients", None),
        (
            "POST",
            f"/api/v1/staff/engagement/clients/{client_active}/risk",
            {"operation": "set_prior", "prior": 0.5, "risk_source": "manual_staff"},
        ),
        (
            "POST",
            f"/api/v1/staff/engagement/clients/{client_active}/recommend-strategy",
            {"weight_profile": "balanced"},
        ),
        ("GET", f"/api/v1/staff/engagement/clients/{client_active}/decisions", None),
    ]
    for method, path, body in protected_requests:
        unauth = client.request(method, path, json=body)
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "UNAUTHENTICATED"

        forbidden = client.request(method, path, headers=client_headers, json=body)
        assert forbidden.status_code == 403
        assert forbidden.json()["error"]["code"] == "FORBIDDEN"

    # Unassigned client returns 404 on single-client routes and creates no DB side effects
    unassigned_risk = client.post(
        f"/api/v1/staff/engagement/clients/{client_unassigned}/risk",
        headers=staff_a_headers,
        json={"operation": "set_prior", "prior": 0.4, "risk_source": "manual_staff"},
    )
    assert unassigned_risk.status_code == 404
    assert unassigned_risk.json()["error"]["code"] == "NOT_FOUND"

    unassigned_dss = client.post(
        f"/api/v1/staff/engagement/clients/{client_unassigned}/recommend-strategy",
        headers=staff_a_headers,
        json={"weight_profile": "balanced"},
    )
    assert unassigned_dss.status_code == 404
    assert unassigned_dss.json()["error"]["code"] == "NOT_FOUND"

    unassigned_decisions = client.get(
        f"/api/v1/staff/engagement/clients/{client_unassigned}/decisions",
        headers=staff_a_headers,
    )
    assert unassigned_decisions.status_code == 404
    assert unassigned_decisions.json()["error"]["code"] == "NOT_FOUND"

    with session_factory() as db:
        assert db.scalars(select(RiskUpdate).where(RiskUpdate.client_id == client_unassigned)).all() == []
        assert len(db.scalars(select(RetentionDecision).where(RetentionDecision.client_id == client_unassigned)).all()) == 1

    # GET /clients returns assigned clients ONLY, including no_visits_yet
    list_res = client.get("/api/v1/staff/engagement/clients", headers=staff_a_headers)
    assert list_res.status_code == 200
    items = list_res.json()["items"]
    by_id = {item["client_id"]: item for item in items}
    assert set(by_id.keys()) == {
        str(client_active),
        str(client_sleeping),
        str(client_returning),
        str(client_no_visits),
    }
    assert str(client_unassigned) not in by_id

    no_visit_item = by_id[str(client_no_visits)]
    assert no_visit_item == {
        "client_id": str(client_no_visits),
        "visit_status": "no_visits_yet",
        "last_visited_at": None,
        "days_absent": None,
        "current_status": None,
        "previous_status": None,
        "is_returning": False,
        "returning_since": None,
        "early_signal": False,
        "risk_score": None,
        "risk_source": None,
        "risk_model_version": None,
        "risk_updated_at": None,
        "enabled_channels": ["email"],
    }

    active_item = by_id[str(client_active)]
    assert active_item["visit_status"] == "has_visits"
    assert active_item["days_absent"] >= 2
    assert active_item["current_status"] == "active"
    assert active_item["previous_status"] is None
    assert active_item["is_returning"] is False
    assert active_item["returning_since"] is None
    assert active_item["early_signal"] is False
    assert active_item["risk_score"] == pytest.approx(0.30)
    assert active_item["risk_source"] == "manual_staff"
    assert active_item["risk_model_version"] == "manual_prior_v1"
    assert active_item["risk_updated_at"] is not None
    assert active_item["enabled_channels"] == ["inbox", "email"]

    sleeping_item = by_id[str(client_sleeping)]
    assert sleeping_item["visit_status"] == "has_visits"
    assert sleeping_item["days_absent"] >= 14
    assert sleeping_item["current_status"] == "sleeping"
    assert sleeping_item["previous_status"] == "active"
    assert sleeping_item["is_returning"] is False
    assert sleeping_item["early_signal"] is True
    assert sleeping_item["enabled_channels"] == ["inbox"]

    returning_item = by_id[str(client_returning)]
    assert returning_item["visit_status"] == "has_visits"
    assert returning_item["current_status"] == "active"
    assert returning_item["previous_status"] == "sleeping"
    assert returning_item["is_returning"] is True
    assert returning_item["returning_since"] is not None
    assert ensure_utc(datetime.fromisoformat(returning_item["returning_since"])) == visit_1d

    empty_res = client.get("/api/v1/staff/engagement/clients", headers=staff_b_headers)
    assert empty_res.status_code == 200
    assert empty_res.json() == {"items": [], "total": 0, "has_more": False}


def test_staff_risk_prior_and_bayesian_update_endpoint_blocks_duplicate_signal(retention_api_client):
    client, session_factory, as_actor = retention_api_client
    sidorov_id = uuid4()
    petrov_id = uuid4()
    no_visits_id = uuid4()
    staff_headers = as_actor(
        uuid4(),
        role="staff",
        assigned_clients=[sidorov_id, petrov_id, no_visits_id],
    )

    now_utc = datetime.now(timezone.utc)
    visit_1d = now_utc - timedelta(days=1)
    visit_15d = now_utc - timedelta(days=15)

    with session_factory() as db:
        db.add_all(
            [
                ActivitySummary(
                    client_id=sidorov_id,
                    last_visit_id=uuid4(),
                    last_visited_at=visit_1d,
                    absence_period_key="p-sidorov-1",
                    risk_score=None,
                    next_check_at=now_utc + timedelta(days=1),
                    current_status="active",
                    previous_status="sleeping",
                    returning_since=visit_1d,
                ),
                ActivitySummary(
                    client_id=petrov_id,
                    last_visit_id=uuid4(),
                    last_visited_at=visit_15d,
                    absence_period_key="p-petrov-1",
                    risk_score=None,
                    next_check_at=now_utc,
                    current_status="sleeping",
                    previous_status="active",
                    returning_since=None,
                ),
            ]
        )
        db.commit()

    # Client with no confirmed visits returns 409 NO_CONFIRMED_VISIT
    no_visit_prior = client.post(
        f"/api/v1/staff/engagement/clients/{no_visits_id}/risk",
        headers=staff_headers,
        json={"operation": "set_prior", "prior": 0.85, "risk_source": "manual_staff"},
    )
    assert no_visit_prior.status_code == 409
    assert no_visit_prior.json()["error"]["code"] == "NO_CONFIRMED_VISIT"

    no_visit_bayes = client.post(
        f"/api/v1/staff/engagement/clients/{no_visits_id}/risk",
        headers=staff_headers,
        json={"operation": "bayesian_update", "preset": "return_visit_confirmed", "prior": 0.85},
    )
    assert no_visit_bayes.status_code == 409
    assert no_visit_bayes.json()["error"]["code"] == "NO_CONFIRMED_VISIT"

    # 1. set_prior 0.85 -> 200
    prior_res = client.post(
        f"/api/v1/staff/engagement/clients/{sidorov_id}/risk",
        headers=staff_headers,
        json={"operation": "set_prior", "prior": 0.85, "risk_source": "manual_staff"},
    )
    assert prior_res.status_code == 200
    prior_body = prior_res.json()
    assert prior_body["client_id"] == str(sidorov_id)
    assert prior_body["operation"] == "set_prior"
    assert prior_body["evidence_key"].startswith("prior:")
    assert prior_body["prior_score"] is None
    assert prior_body["risk_score"] == pytest.approx(0.85)
    assert prior_body["risk_source"] == "manual_staff"
    assert prior_body["risk_model_version"] == "manual_prior_v1"
    assert prior_body["risk_updated_at"] is not None
    assert prior_body["current_status"] == "active"
    assert prior_body["previous_status"] == "sleeping"
    assert prior_body["is_returning"] is True

    # 2. bayesian_update (return_visit_confirmed) -> 200 with 0.5484 and unchanged status
    update_res = client.post(
        f"/api/v1/staff/engagement/clients/{sidorov_id}/risk",
        headers=staff_headers,
        json={"operation": "bayesian_update", "preset": "return_visit_confirmed"},
    )
    assert update_res.status_code == 200
    update_body = update_res.json()
    assert update_body["client_id"] == str(sidorov_id)
    assert update_body["operation"] == "bayesian_update"
    assert update_body["evidence_key"] == "return_visit:p-sidorov-1"
    assert update_body["prior_score"] == pytest.approx(0.85)
    assert update_body["risk_score"] == pytest.approx(0.5484, abs=1e-3)
    assert update_body["risk_source"] == "return_visit_confirmed"
    assert update_body["risk_model_version"] == "bayes_v1_reference"
    assert update_body["current_status"] == "active"
    assert update_body["previous_status"] == "sleeping"
    assert update_body["is_returning"] is True

    # 3. Second identical call -> 409 DUPLICATE_RISK_SIGNAL without changing risk_score
    dup_res = client.post(
        f"/api/v1/staff/engagement/clients/{sidorov_id}/risk",
        headers=staff_headers,
        json={"operation": "bayesian_update", "preset": "return_visit_confirmed"},
    )
    assert dup_res.status_code == 409
    assert dup_res.json()["error"]["code"] == "DUPLICATE_RISK_SIGNAL"

    with session_factory() as db:
        summary = db.get(ActivitySummary, sidorov_id)
        assert summary is not None
        assert summary.risk_score == pytest.approx(0.5484, abs=1e-3)
        assert summary.current_status == "active"
        assert summary.previous_status == "sleeping"

    clients_after = client.get("/api/v1/staff/engagement/clients", headers=staff_headers)
    assert clients_after.status_code == 200
    sidorov_row = next(item for item in clients_after.json()["items"] if item["client_id"] == str(sidorov_id))
    assert sidorov_row["risk_score"] == pytest.approx(0.5484, abs=1e-3)
    assert sidorov_row["risk_source"] == "return_visit_confirmed"
    assert sidorov_row["risk_model_version"] == "bayes_v1_reference"
    assert sidorov_row["current_status"] == "active"
    assert sidorov_row["previous_status"] == "sleeping"
    assert sidorov_row["is_returning"] is True
    assert sidorov_row["early_signal"] is False

    # 4. Petrov contraindication_complaint preserves sleeping status
    petrov_res = client.post(
        f"/api/v1/staff/engagement/clients/{petrov_id}/risk",
        headers=staff_headers,
        json={
            "operation": "bayesian_update",
            "preset": "contraindication_complaint",
            "evidence_ref": "knee-pain-1",
            "prior": 0.58,
        },
    )
    assert petrov_res.status_code == 200
    petrov_body = petrov_res.json()
    assert petrov_body["risk_score"] == pytest.approx(0.8178, abs=1e-3)
    assert petrov_body["current_status"] == "sleeping"
    assert petrov_body["previous_status"] == "active"
    assert petrov_body["is_returning"] is False

    # 5. Custom likelihoods work and reject duplicate evidence_ref
    custom_res = client.post(
        f"/api/v1/staff/engagement/clients/{petrov_id}/risk",
        headers=staff_headers,
        json={
            "operation": "bayesian_update",
            "preset": "custom",
            "evidence_ref": "coach-call-1",
            "p_e_given_h": 0.60,
            "p_e_given_not_h": 0.30,
            "evidence_source": "coach_phone_call",
        },
    )
    assert custom_res.status_code == 200
    assert custom_res.json()["evidence_key"] == "custom:coach-call-1"

    # 6. Strict validation (422 INVALID_INPUT)
    bad_payloads = [
        {"operation": "set_prior", "prior": 0.5, "risk_source": "manual", "extra": 1},
        {"operation": "set_prior", "prior": True, "risk_source": "manual"},
        {"operation": "set_prior", "prior": 0.5, "risk_source": "manual", "preset": "custom"},
        {"operation": "set_prior", "prior": 1.2, "risk_source": "manual"},
        {"operation": "set_prior", "prior": 0.5, "risk_source": "   "},
        {"operation": "bayesian_update", "preset": "return_visit_confirmed", "risk_source": "manual"},
        {"operation": "bayesian_update", "preset": "unknown"},
        {"operation": "bayesian_update", "preset": "custom", "evidence_ref": "c2", "p_e_given_h": 0.5, "p_e_given_not_h": 0.5},
    ]
    for bad in bad_payloads:
        err = client.post(
            f"/api/v1/staff/engagement/clients/{sidorov_id}/risk",
            headers=staff_headers,
            json=bad,
        )
        assert err.status_code == 422, f"Expected 422 for {bad!r}"
        assert err.json()["error"]["code"] == "INVALID_INPUT"


def test_recommend_strategy_and_decision_history_endpoints(retention_api_client):
    client, session_factory, as_actor = retention_api_client
    client_id = uuid4()
    staff_headers = as_actor(uuid4(), role="staff", assigned_clients=[client_id])

    with session_factory() as db:
        db.add(
            DeliveryPreference(
                client_id=client_id,
                inbox_enabled=True,
                email_enabled=True,
                email_address="client@example.test",
            )
        )
        db.commit()

    # 1. Balanced (default channels: inbox + email, push excluded BEFORE Pareto)
    bal_res = client.post(
        f"/api/v1/staff/engagement/clients/{client_id}/recommend-strategy",
        headers=staff_headers,
        json={"weight_profile": "balanced"},
    )
    assert bal_res.status_code == 200
    bal = bal_res.json()
    assert bal["client_id"] == str(client_id)
    assert bal["weight_profile"] == "balanced"
    assert bal["weights"] == {
        "c1_effect": 0.40,
        "c2_profile_fit": 0.25,
        "c3_cost_efficiency": 0.20,
        "c4_low_annoyance": 0.15,
    }
    assert bal["available_channels"] == ["inbox", "email"]
    assert bal["recommended_strategy"] == "Strat_SoftReturnLightPlan"
    assert bal["close_call"] is False
    assert bal["leader_changes_under_alt_weights"] is True
    assert bal["pareto_ids"] == ["Strat_SoftReturnLightPlan", "Strat_PersonalCheckIn"]
    assert [item["strategy_id"] for item in bal["ranked"]] == [
        "Strat_SoftReturnLightPlan",
        "Strat_PersonalCheckIn",
    ]
    assert bal["ranked"][0]["score"] == pytest.approx(0.8100, abs=1e-6)
    assert [item["strategy_id"] for item in bal["excluded"]] == ["MassPromoPush"]
    assert bal["excluded"][0]["reason_code"] == "CHANNEL_UNAVAILABLE"
    assert bal["suggested_campaign_draft"]["channels"] == ["inbox", "email"]
    assert bal["suggested_campaign_draft"]["action_path"] == "/app/plans/current"
    assert bal["model_version"] == "retention_dss_v1"
    assert bal["created_at"] is not None

    # 2. Retention priority with include_unavailable_demo_channels=True -> MassPromoPush enters, close_call=True
    ret_res = client.post(
        f"/api/v1/staff/engagement/clients/{client_id}/recommend-strategy",
        headers=staff_headers,
        json={
            "weight_profile": "retention_priority",
            "include_unavailable_demo_channels": True,
        },
    )
    assert ret_res.status_code == 200
    ret = ret_res.json()
    assert ret["available_channels"] == ["inbox", "email", "push"]
    assert ret["excluded"] == []
    assert ret["recommended_strategy"] == "Strat_PersonalCheckIn"
    assert ret["ranked"][0]["score"] == pytest.approx(0.7500, abs=1e-6)
    assert ret["ranked"][1]["strategy_id"] == "Strat_SoftReturnLightPlan"
    assert ret["ranked"][1]["score"] == pytest.approx(0.7475, abs=1e-6)
    assert any(item["strategy_id"] == "MassPromoPush" for item in ret["ranked"])
    assert ret["close_call"] is True
    assert ret["leader_changes_under_alt_weights"] is True

    # 3. GET /decisions returns persisted snapshots newest first
    hist_res = client.get(
        f"/api/v1/staff/engagement/clients/{client_id}/decisions",
        headers=staff_headers,
    )
    assert hist_res.status_code == 200
    history = hist_res.json()["items"]
    assert [item["decision_id"] for item in history] == [ret["decision_id"], bal["decision_id"]]
    assert history[0]["weight_profile"] == "retention_priority"
    assert history[0]["recommended_strategy"] == "Strat_PersonalCheckIn"
    assert history[0]["close_call"] is True
    assert history[1]["weight_profile"] == "balanced"
    assert history[1]["recommended_strategy"] == "Strat_SoftReturnLightPlan"
    assert history[1]["close_call"] is False

    # 4. Empty body defaults to balanced without demo channels, and custom weights work
    default_res = client.post(
        f"/api/v1/staff/engagement/clients/{client_id}/recommend-strategy",
        headers=staff_headers,
    )
    assert default_res.status_code == 200
    assert default_res.json()["weight_profile"] == "balanced"
    assert default_res.json()["recommended_strategy"] == "Strat_SoftReturnLightPlan"

    custom_res = client.post(
        f"/api/v1/staff/engagement/clients/{client_id}/recommend-strategy",
        headers=staff_headers,
        json={
            "weight_profile": "custom",
            "custom_weights": [0.0, 0.0, 1.0, 0.0],
            "include_unavailable_demo_channels": True,
        },
    )
    assert custom_res.status_code == 200
    assert custom_res.json()["recommended_strategy"] == "MassPromoPush"

    # 5. Strict request validation (422 INVALID_INPUT)
    for bad_dss in [
        {"weight_profile": "balanced", "unexpected": True},
        {"weight_profile": "unknown"},
        {"weight_profile": "custom"},
        {"weight_profile": "custom", "custom_weights": [0.5, 0.5, 0.1, 0.0]},
        {"weight_profile": "custom", "custom_weights": [-0.2, 0.6, 0.3, 0.3]},
        {"weight_profile": "balanced", "custom_weights": [0.25, 0.25, 0.25, 0.25]},
    ]:
        bad_res = client.post(
            f"/api/v1/staff/engagement/clients/{client_id}/recommend-strategy",
            headers=staff_headers,
            json=bad_dss,
        )
        assert bad_res.status_code == 422, f"Expected 422 for {bad_dss!r}"
        assert bad_res.json()["error"]["code"] == "INVALID_INPUT"

    # 6. Decision history caps at 20 newest items
    with session_factory() as db:
        base_time = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        for idx in range(18):
            db.add(
                RetentionDecision(
                    id=uuid4(),
                    client_id=client_id,
                    staff_id=uuid4(),
                    weight_profile="balanced",
                    weights={"c1_effect": 0.4, "c2_profile_fit": 0.25, "c3_cost_efficiency": 0.2, "c4_low_annoyance": 0.15},
                    available_channels=["inbox"],
                    candidates_snapshot=[],
                    pareto_ids=["Strat_SoftReturnLightPlan"],
                    ranked_results=[],
                    recommended_strategy="Strat_SoftReturnLightPlan",
                    close_call=False,
                    model_version="retention_dss_v1",
                    created_at=base_time + timedelta(minutes=idx),
                )
            )
        db.commit()

    capped_res = client.get(
        f"/api/v1/staff/engagement/clients/{client_id}/decisions",
        headers=staff_headers,
    )
    assert capped_res.status_code == 200
    assert len(capped_res.json()["items"]) == 20

    # 7. Zero enabled channels excludes all strategies cleanly
    silent_client_id = uuid4()
    silent_staff_headers = as_actor(uuid4(), role="staff", assigned_clients=[silent_client_id])
    with session_factory() as db:
        db.add(
            DeliveryPreference(
                client_id=silent_client_id,
                inbox_enabled=False,
                email_enabled=False,
                email_address=None,
            )
        )
        db.commit()

    silent_res = client.post(
        f"/api/v1/staff/engagement/clients/{silent_client_id}/recommend-strategy",
        headers=silent_staff_headers,
        json={"weight_profile": "balanced"},
    )
    assert silent_res.status_code == 200
    silent_body = silent_res.json()
    assert silent_body["available_channels"] == []
    assert silent_body["recommended_strategy"] is None
    assert silent_body["suggested_campaign_draft"] is None
    assert silent_body["ranked"] == []
    assert len(silent_body["excluded"]) == 4

    silent_hist = client.get(
        f"/api/v1/staff/engagement/clients/{silent_client_id}/decisions",
        headers=silent_staff_headers,
    )
    assert silent_hist.status_code == 200
    assert len(silent_hist.json()["items"]) == 1
    assert silent_hist.json()["items"][0]["recommended_strategy"] is None
    assert len(silent_hist.json()["items"][0]["excluded"]) == 4



def test_retention_pagination_stable_authorized(retention_api_client, monkeypatch):
    web, factory, as_actor = retention_api_client
    visited = sorted([uuid4() for _ in range(100)])
    no_visit, foreign = uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    with factory.begin() as db:
        for cid in [*visited, foreign]:
            at = now - timedelta(days=30 if cid == visited[-1] or cid == foreign else 5)
            db.add(ActivitySummary(client_id=cid, last_visit_id=uuid4(), last_visited_at=at,
                                   next_check_at=now, absence_period_key=str(uuid4())))
    headers = as_actor(uuid4(), assigned_clients=[no_visit, *reversed(visited), visited[0]], labels={
        str(visited[0]): 'Клиент-Анна', str(foreign): 'SECRET-FOREIGN', str(no_visit): 'No Visits',
    })
    path = '/api/v1/staff/engagement/clients'
    first = web.get(path, headers=headers, params={'limit': 100}).json()
    second = web.get(path, headers=headers, params={'limit': 100, 'offset': 100}).json()
    assert first['total'] == second['total'] == 101
    assert first['has_more'] is True and second['has_more'] is False
    assert [row['client_id'] for row in first['items']] == [str(visited[-1]), *map(str, visited[:-1])]
    assert [row['client_id'] for row in second['items']] == [str(no_visit)]
    assert second['items'][0]['visit_status'] == 'no_visits_yet'
    found = web.get(path, headers=headers, params={'q': ' АННА '}).json()
    assert found['total'] == 1 and found['items'][0]['client_id'] == str(visited[0])
    assert found['items'][0]['username'] == 'Клиент-Анна'
    for query in ('SECRET-FOREIGN', str(foreign)):
        assert web.get(path, headers=headers, params={'q': query}).json() == {'items': [], 'total': 0, 'has_more': False}
    assert web.get(path, headers=headers, params={'offset': 101}).json() == {'items': [], 'total': 101, 'has_more': False}
    for invalid in ({'limit': 0}, {'limit': 101}, {'offset': -1}, {'q': 'x' * 101}):
        assert web.get(path, headers=headers, params=invalid).status_code == 422


def test_legacy_client_metadata_still_supported(retention_api_client):
    web, _, as_actor = retention_api_client
    cid = uuid4()
    headers = as_actor(uuid4(), assigned_clients=[cid])
    result = web.get('/api/v1/staff/engagement/clients', params={'q': str(cid)}, headers=headers).json()
    assert result['total'] == 1 and result['has_more'] is False
    assert result['items'][0]['client_id'] == str(cid)
    assert 'username' not in result['items'][0]


def test_risk_update_returns_recomputed_early_signal(retention_api_client):
    web, factory, as_actor = retention_api_client
    cid = uuid4()
    now = datetime.now(timezone.utc)
    with factory.begin() as db:
        db.add(ActivitySummary(
            client_id=cid, last_visit_id=uuid4(), last_visited_at=now - timedelta(days=9),
            next_check_at=now, absence_period_key=str(uuid4()),
        ))
    headers = as_actor(uuid4(), assigned_clients=[cid])
    low = web.post(f'/api/v1/staff/engagement/clients/{cid}/risk', headers=headers, json={
        'operation': 'set_prior', 'prior': 0.30, 'risk_source': 'manual',
    })
    assert low.status_code == 200 and low.json()['early_signal'] is False
    high = web.post(f'/api/v1/staff/engagement/clients/{cid}/risk', headers=headers, json={
        'operation': 'set_prior', 'prior': 0.65, 'risk_source': 'manual',
    })
    assert high.status_code == 200 and high.json()['early_signal'] is True
