from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.clock import club_tz, utc_now
from backend.common import COOKIE
from backend.training import main as training_main
from backend.training import plan_requests as plan_requests_mod
from backend.training import publication as publication_mod
from backend.training import visit_models, workout_models  # noqa: F401
from backend.training.db import database
from backend.training.models import (
    Base as TrainingBase,
    Plan,
    PlanExecutionCheck,
    PlanItem,
    PlanOption,
    PlanRequest,
    PlanSessionRow,
    PlanVersion,
)
from backend.training.visit_models import Visit
from backend.training.workout_models import WorkoutSession

LIMITATION_IRI = "http://www.example.org/sports-club-ai#KneeInjury"
SQUATS_IRI = "http://www.example.org/sports-club-ai#squats"
PLANK_IRI = "http://www.example.org/sports-club-ai#plank"


@pytest.fixture
def training_env(monkeypatch):
    monkeypatch.setenv("CLUB_TIMEZONE", "Asia/Novosibirsk")
    monkeypatch.setenv("CLIENTS_URL", "http://clients.internal")
    monkeypatch.setenv("CATALOG_URL", "http://catalog.internal")
    monkeypatch.setenv("SERVICE_KEY", "test-service-key")
    monkeypatch.delenv("LOAD_ADJUSTMENT_POLICY", raising=False)
    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TrainingBase.metadata.create_all(engine)
    session_factory = lambda: Session(engine, expire_on_commit=False)

    monkeypatch.setattr(plan_requests_mod, "lock_client", lambda db, actor: None)
    monkeypatch.setattr(publication_mod, "lock_client", lambda db, actor: None)

    state = {
        "sessions": {},
        "staff_clients": {},
        "contexts": {},
        "catalog_source": "owl_v2_2",
        "catalog_version": "cat-v1",
        "known_conflicts": {},
        "max_session_minutes": 60,
        "on_evaluate_hook": None,
    }

    def _default_context(client_id: UUID) -> dict:
        ctx = state["contexts"].get(client_id)
        if ctx is not None:
            return ctx
        return {
            "client_id": str(client_id),
            "readiness": "ready",
            "context_version": str(UUID(int=1)),
            "revision_id": str(UUID(int=2)),
            "answers": {
                "goal_code": "strength",
                "sessions_per_week": 2,
                "available_weekdays": [1, 4],
                "max_session_minutes": state["max_session_minutes"],
                "preferred_session_minutes": 30,
                "available_equipment_ids": ["bodyweight"],
                "limitations_status": "none_confirmed",
                "limitation_iris": [],
            },
            "profile_version": str(UUID(int=3)),
            "profile": {"training_level": "beginner"},
        }

    def _mock_auth_get(url, headers=None, cookies=None, timeout=None):
        if url == "http://clients.internal/internal/v1/auth/session":
            token = (cookies or {}).get(COOKIE)
            if not token or token not in state["sessions"]:
                return httpx.Response(401, json={"error": "unauthenticated"}, request=httpx.Request("GET", url))
            actor_id, role = state["sessions"][token]
            return httpx.Response(200, json={"client_id": str(actor_id), "role": role}, request=httpx.Request("GET", url))
        if url == "http://clients.internal/internal/v1/auth/staff/clients":
            token = (cookies or {}).get(COOKIE)
            actor_id, _ = state["sessions"][token]
            ids = [str(cid) for cid in state["staff_clients"].get(actor_id, [])]
            return httpx.Response(200, json={"client_ids": ids}, request=httpx.Request("GET", url))
        if url.startswith("http://clients.internal/internal/v1/clients/") and url.endswith("/plan-context"):
            client_id = UUID(url.split("/")[-2])
            return httpx.Response(200, json=_default_context(client_id), request=httpx.Request("GET", url))
        raise AssertionError(f"Unexpected GET {url}")

    def _mock_catalog_post(url, headers=None, json=None, timeout=None):
        assert url == "http://catalog.internal/internal/v1/catalog/evaluate-candidates"
        if state["on_evaluate_hook"] is not None:
            state["on_evaluate_hook"]()
        limitation_iris = json.get("limitation_iris", [])
        context_version = json["context_version"]
        candidates = []
        for iri in json["exercise_iris"]:
            conflicts = state["known_conflicts"].get(iri, [])
            evidence = (
                {
                    "state": "confirmed_for_scope",
                    "profile_scope": None,
                    "covered_limitation_iris": limitation_iris,
                    "context_version": context_version,
                }
                if limitation_iris
                else {
                    "state": "confirmed_for_scope",
                    "profile_scope": "none_confirmed",
                    "covered_limitation_iris": None,
                    "context_version": context_version,
                }
            )
            candidates.append(
                {
                    "exercise_iri": iri,
                    "display_name": "Приседания" if iri == SQUATS_IRI else "Планка",
                    "exercise_focus": "strength",
                    "estimated_position_minutes": 10,
                    "required_equipment_ids": ["bodyweight"],
                    "known_contraindication_iris": conflicts,
                    "is_catalog_verified": True,
                    "evidence": evidence,
                }
            )
        return httpx.Response(
            200,
            json={
                "catalog_version": state["catalog_version"],
                "source": state["catalog_source"],
                "candidates": candidates,
                "unknown_iris": [],
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr("backend.auth_client.httpx.get", _mock_auth_get)
    monkeypatch.setattr("backend.catalog.client.httpx.post", _mock_catalog_post)

    def _override_db():
        with session_factory() as db:
            yield db

    training_main.app.dependency_overrides[database] = _override_db

    def _as_actor(actor_id: UUID, role: str = "client", assigned: list[UUID] | None = None) -> dict[str, str]:
        token = f"tok-{uuid4()}"
        state["sessions"][token] = (actor_id, role)
        if role == "staff":
            state["staff_clients"][actor_id] = list(assigned or [])
        return {"Cookie": f"{COOKIE}={token}"}

    def _seed_active_plan(
        *,
        reps: int = 10,
        duration_seconds: int = 45,
        sets_reps: int = 3,
        sets_timed: int = 2,
        status: str = "active",
    ) -> tuple[UUID, UUID, UUID, UUID]:
        client_id = uuid4()
        from backend.training.templates import load_template_version
        from backend.training.validation import POLICY_VERSION

        ctx = _default_context(client_id)
        input_versions = {
            "context_version": ctx["context_version"],
            "profile_version": ctx["profile_version"],
            "catalog_version": state["catalog_version"],
            "template_version": load_template_version(),
            "evaluation_policy_version": POLICY_VERSION,
        }
        with session_factory() as db:
            req = PlanRequest(
                id=uuid4(),
                client_id=client_id,
                initiated_by=client_id,
                mode="new_plan",
                context_snapshot=ctx,
                input_versions=input_versions,
                result_status="options_ready",
                diagnostics=[],
            )
            opt = PlanOption(
                id=uuid4(),
                request_id=req.id,
                rank=1,
                template_key="strength_2",
                template_level="beginner",
                snapshot=[],
                explanation={},
            )
            plan = Plan(id=uuid4(), client_id=client_id)
            db.add_all([req, opt, plan])
            db.flush()
            ver = PlanVersion(
                id=uuid4(),
                plan_id=plan.id,
                version_no=1,
                previous_version_id=None,
                source_option_id=opt.id,
                status=status,
                input_versions=input_versions,
                published_at=datetime.now(timezone.utc) - timedelta(days=20),
            )
            db.add(ver)
            db.flush()
            plan.current_version_id = ver.id

            sess1 = PlanSessionRow(
                id=uuid4(),
                plan_version_id=ver.id,
                weekday=1,
                sequence_no=1,
                overhead_minutes=5,
                estimated_total_minutes=25,
            )
            sess2 = PlanSessionRow(
                id=uuid4(),
                plan_version_id=ver.id,
                weekday=4,
                sequence_no=2,
                overhead_minutes=5,
                estimated_total_minutes=15,
            )
            db.add_all([sess1, sess2])
            db.flush()

            item1 = PlanItem(
                id=uuid4(),
                plan_session_id=sess1.id,
                position_no=1,
                exercise_iri=SQUATS_IRI,
                display_name="Приседания",
                slot_focus="strength",
                prescription={"kind": "reps", "sets": sets_reps, "reps": reps, "rest_seconds": 60},
                estimated_position_minutes=10,
            )
            item2 = PlanItem(
                id=uuid4(),
                plan_session_id=sess1.id,
                position_no=2,
                exercise_iri=PLANK_IRI,
                display_name="Планка",
                slot_focus="strength",
                prescription={"kind": "timed", "sets": sets_timed, "duration_seconds": duration_seconds, "rest_seconds": 30},
                estimated_position_minutes=10,
            )
            item3 = PlanItem(
                id=uuid4(),
                plan_session_id=sess2.id,
                position_no=1,
                exercise_iri=SQUATS_IRI,
                display_name="Приседания",
                slot_focus="strength",
                prescription={"kind": "reps", "sets": sets_reps, "reps": reps},
                estimated_position_minutes=10,
            )
            db.add_all([item1, item2, item3])
            db.add(
                PlanExecutionCheck(
                    plan_version_id=ver.id,
                    checked_input_versions=input_versions,
                    result="passed",
                    reason_codes=[],
                    estimated_session_minutes=[25, 15],
                )
            )
            db.commit()
            return client_id, plan.id, ver.id, item1.id

    try:
        with TestClient(training_main.app) as client:
            yield client, session_factory, state, _as_actor, _seed_active_plan, _default_context
    finally:
        training_main.app.dependency_overrides.clear()
        engine.dispose()


def test_mamdani_exact_anchor_rpe7_d10_and_monotonicity():
    from backend.training.mamdani import MAMDANI_MODEL_VERSION, evaluate_mamdani

    anchor = evaluate_mamdani(rpe=7, break_days=10)
    assert anchor.model_version == MAMDANI_MODEL_VERSION == "mamdani_v1_rule_based"
    assert anchor.k_load == pytest.approx(0.720, abs=0.002)
    assert anchor.rpe == 7
    assert anchor.break_days == 10
    assert anchor.effective_break_days == 10
    assert anchor.rpe_memberships["medium"] == pytest.approx(0.5)
    assert anchor.rpe_memberships["high"] == pytest.approx(0.5)
    assert anchor.break_memberships["moderate"] == pytest.approx(1.0)
    assert len(anchor.activated_rules) == 2

    # Monotonicity across canonical regime centers and bounded single-MF centroid tolerance (<= 0.003) on full grid
    for d in (2, 10, 20):
        assert evaluate_mamdani(9, d).k_load <= evaluate_mamdani(6, d).k_load <= evaluate_mamdani(2, d).k_load
    for r in (2, 6, 9):
        assert evaluate_mamdani(r, 20).k_load <= evaluate_mamdani(r, 10).k_load <= evaluate_mamdani(r, 2).k_load
    assert evaluate_mamdani(8, 10).k_load < evaluate_mamdani(7, 10).k_load < evaluate_mamdani(6, 10).k_load
    assert evaluate_mamdani(7, 20).k_load < evaluate_mamdani(7, 10).k_load < evaluate_mamdani(7, 2).k_load

    for rpe in range(1, 11):
        for break_days in range(0, 31):
            cur = evaluate_mamdani(rpe=rpe, break_days=break_days).k_load
            assert 0.50 <= cur <= 1.10
            if rpe < 10:
                assert evaluate_mamdani(rpe=rpe + 1, break_days=break_days).k_load <= cur + 0.003
            if break_days < 30:
                assert evaluate_mamdani(rpe=rpe, break_days=break_days + 1).k_load <= cur + 0.003

    # Clamping above 30 days
    clamped = evaluate_mamdani(rpe=6, break_days=45)
    at_30 = evaluate_mamdani(rpe=6, break_days=30)
    assert clamped.break_days == 45
    assert clamped.effective_break_days == 30
    assert clamped.k_load == at_30.k_load

    for bad_rpe, bad_days in [(0, 5), (11, 5), (5, -1), (True, 5), (5, False)]:
        with pytest.raises(ValueError):
            evaluate_mamdani(rpe=bad_rpe, break_days=bad_days)


def test_current_plan_requires_revalidation_after_the_duration_policy_changes(training_env, monkeypatch):
    client, session_factory, state, as_actor, seed_active_plan, _ = training_env
    monkeypatch.setattr("backend.training.current_plan.lock_client", lambda db, actor: None)
    state["max_session_minutes"] = 25
    client_id, _, version_id, _ = seed_active_plan(duration_seconds=900)
    with session_factory() as db:
        check = db.get(PlanExecutionCheck, version_id)
        check.checked_input_versions = check.checked_input_versions | {"evaluation_policy_version": "plan-mvp-1"}
        db.commit()
    cookies = as_actor(client_id)

    current = client.get("/api/v1/plans/current", headers=cookies).json()["current"]
    assert current["blocked_reason"] == "REVALIDATION_REQUIRED"
    assert current["execution_allowed"] is False

    checked = client.post("/api/v1/plans/current/revalidate", headers=cookies, json={"plan_version_id": str(version_id)})
    assert checked.status_code == 200, checked.text
    assert checked.json()["execution_allowed"] is False
    assert checked.json()["reason_codes"] == ["SESSION_TIME_LIMIT_EXCEEDED"]


@pytest.mark.parametrize("catalog_source", ["owl_v2_2", "synthetic"])
def test_soft_return_enabled_by_default_and_scales_only_reps_or_duration(
    training_env, monkeypatch, catalog_source
):
    client, _, state, as_actor, seed_active_plan, _ = training_env
    if catalog_source == "synthetic":
        monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    state["catalog_source"] = catalog_source

    client_id, _, ver_id, _ = seed_active_plan(reps=10, duration_seconds=45, sets_reps=3, sets_timed=2)
    cookies = as_actor(client_id, "client")

    resp = client.post(
        "/api/v1/plans/requests",
        headers=cookies | {"Idempotency-Key": f"sr-default-{catalog_source}"},
        json={
            "mode": "soft_return",
            "base_plan_version_id": str(ver_id),
            "break_days": 10,
            "rpe": 7,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "options_ready"
    assert body["review"] is None
    assert body["base_plan_version_id"] == str(ver_id)

    sr = body["soft_return"]
    assert sr["model_version"] == "mamdani_v1_rule_based"
    assert sr["base_version_no"] == 1
    assert sr["break_days"] == 10
    assert sr["break_days_source"] == "explicit"
    assert sr["rpe"] == 7
    assert sr["rpe_source"] == "explicit"
    assert sr["k_load"] == pytest.approx(0.720, abs=0.002)
    assert len(sr["changes"]) == 3

    expected_reps = max(1, int(10 * sr["k_load"]))
    expected_duration = max(1, int(45 * sr["k_load"]))
    option = body["options"][0]
    assert option["sessions"][0]["positions"][0]["prescription"] == {
        "kind": "reps",
        "sets": 3,
        "reps": expected_reps,
        "rest_seconds": 60,
    }
    assert option["sessions"][0]["positions"][1]["prescription"] == {
        "kind": "timed",
        "sets": 2,
        "duration_seconds": expected_duration,
        "rest_seconds": 30,
    }
    assert option["sessions"][1]["positions"][0]["prescription"] == {
        "kind": "reps",
        "sets": 3,
        "reps": expected_reps,
        "rest_seconds": None,
    }

    # Replay with same Idempotency-Key returns 200 with exact snapshot; different payload returns 409
    replay = client.post(
        "/api/v1/plans/requests",
        headers=cookies | {"Idempotency-Key": f"sr-default-{catalog_source}"},
        json={
            "mode": "soft_return",
            "base_plan_version_id": str(ver_id),
            "break_days": 10,
            "rpe": 7,
        },
    )
    assert replay.status_code == 200
    assert replay.json() == body
    assert client.get(f"/api/v1/plans/requests/{body['request_id']}", headers=cookies).json() == body

    conflict = client.post(
        "/api/v1/plans/requests",
        headers=cookies | {"Idempotency-Key": f"sr-default-{catalog_source}"},
        json={
            "mode": "soft_return",
            "base_plan_version_id": str(ver_id),
            "break_days": 12,
            "rpe": 7,
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_soft_return_resolves_break_days_from_visits_and_returns_needs_info_when_missing(training_env):
    from backend.training.soft_return import resolve_rpe

    client, session_factory, _, as_actor, seed_active_plan, _ = training_env
    now = utc_now()
    tz = club_tz()
    local_today_noon = datetime.combine(now.astimezone(tz).date(), datetime.min.time(), tzinfo=tz) + timedelta(hours=12)

    # Case 1: 0 visits & omitted break_days -> needs_info BREAK_DAYS_REQUIRED
    c0, _, v0, _ = seed_active_plan()
    resp0 = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c0) | {"Idempotency-Key": "sr-no-visits"},
        json={"mode": "soft_return", "base_plan_version_id": str(v0)},
    )
    assert resp0.status_code == 201, resp0.text
    b0 = resp0.json()
    assert b0["status"] == "needs_info"
    assert b0["options"] == []
    assert b0["review"] is None
    assert b0["soft_return"]["reason_codes"] == ["BREAK_DAYS_REQUIRED"]
    assert b0["soft_return"]["break_days"] is None
    assert b0["soft_return"]["k_load"] is None

    # Case 2: 2 visits (-15d and today -> since_latest == 0, prior_gap == 15) + default RPE 5
    c2, _, v2, _ = seed_active_plan()
    with session_factory() as db:
        db.add_all([
            Visit(id=uuid4(), client_id=c2, staff_id=uuid4(), visited_at=(local_today_noon - timedelta(days=15)).astimezone(timezone.utc)),
            Visit(id=uuid4(), client_id=c2, staff_id=uuid4(), visited_at=local_today_noon.astimezone(timezone.utc)),
        ])
        db.commit()
    resp2 = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c2) | {"Idempotency-Key": "sr-two-visits"},
        json={"mode": "soft_return", "base_plan_version_id": str(v2)},
    )
    assert resp2.status_code == 201, resp2.text
    b2 = resp2.json()
    assert b2["status"] == "options_ready"
    assert b2["soft_return"]["break_days"] == 15
    assert b2["soft_return"]["break_days_source"] == "confirmed_visits"
    assert b2["soft_return"]["rpe"] == 5
    assert b2["soft_return"]["rpe_source"] == "default_neutral"

    # Case 3: 1 visit (-10d -> since_latest == 10) + recent workout RPE 8 within 14d
    c1, _, v1, _ = seed_active_plan()
    with session_factory() as db:
        sess_row = db.scalar(select(PlanSessionRow).where(PlanSessionRow.plan_version_id == v1))
        db.add(Visit(id=uuid4(), client_id=c1, staff_id=uuid4(), visited_at=(local_today_noon - timedelta(days=10)).astimezone(timezone.utc)))
        db.add(WorkoutSession(
            id=uuid4(),
            client_id=c1,
            plan_version_id=v1,
            plan_session_id=sess_row.id,
            started_at=now - timedelta(days=3),
            rpe=8,
            high_fatigue=False,
        ))
        db.commit()
    resp1 = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c1) | {"Idempotency-Key": "sr-one-visit"},
        json={"mode": "soft_return", "base_plan_version_id": str(v1)},
    )
    assert resp1.status_code == 201, resp1.text
    b1 = resp1.json()
    assert b1["status"] == "options_ready"
    assert b1["soft_return"]["break_days"] == 10
    assert b1["soft_return"]["break_days_source"] == "confirmed_visits"
    assert b1["soft_return"]["rpe"] == 8
    assert b1["soft_return"]["rpe_source"] == "latest_workout"

    # Verify resolve_rpe ignores workouts older than 14d
    with session_factory() as db:
        sess_row = db.scalar(select(PlanSessionRow).where(PlanSessionRow.plan_version_id == v2))
        db.add(WorkoutSession(
            id=uuid4(),
            client_id=c2,
            plan_version_id=v2,
            plan_session_id=sess_row.id,
            started_at=now - timedelta(days=15),
            rpe=9,
        ))
        db.commit()
        assert resolve_rpe(db, c2, v2, None, now) == (5, "default_neutral")

    # Case 4: 1 visit today only -> since_latest == 0, no prior gap -> needs_info
    # Also 2 visits both today -> since_latest == 0, prior_gap == 0 -> needs_info
    c_today, _, v_today, _ = seed_active_plan()
    with session_factory() as db:
        db.add(Visit(id=uuid4(), client_id=c_today, staff_id=uuid4(), visited_at=local_today_noon.astimezone(timezone.utc)))
        db.commit()
    resp_today = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c_today) | {"Idempotency-Key": "sr-today-only"},
        json={"mode": "soft_return", "base_plan_version_id": str(v_today)},
    )
    assert resp_today.status_code == 201
    assert resp_today.json()["status"] == "needs_info"
    assert resp_today.json()["soft_return"]["reason_codes"] == ["BREAK_DAYS_REQUIRED"]

    with session_factory() as db:
        db.add(Visit(id=uuid4(), client_id=c_today, staff_id=uuid4(), visited_at=(local_today_noon - timedelta(hours=2)).astimezone(timezone.utc)))
        db.commit()
    resp_two_today = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c_today) | {"Idempotency-Key": "sr-two-today"},
        json={"mode": "soft_return", "base_plan_version_id": str(v_today)},
    )
    assert resp_two_today.status_code == 201
    assert resp_two_today.json()["status"] == "needs_info"
    assert resp_two_today.json()["soft_return"]["reason_codes"] == ["BREAK_DAYS_REQUIRED"]

    # Case 5: rpe=2, break_days=2 -> k_load >= 1.0 -> no_options NO_SOFT_RETURN_REDUCTION_NEEDED
    resp_no_red = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c0) | {"Idempotency-Key": "sr-no-reduction"},
        json={"mode": "soft_return", "base_plan_version_id": str(v0), "break_days": 2, "rpe": 2},
    )
    assert resp_no_red.status_code == 201
    bnr = resp_no_red.json()
    assert bnr["status"] == "no_options"
    assert bnr["soft_return"]["k_load"] >= 1.0
    assert bnr["soft_return"]["reason_codes"] == ["NO_SOFT_RETURN_REDUCTION_NEEDED"]

    # Case 6: All positions at 1 with k_load < 1.0 -> no_options NO_ADJUSTABLE_LOAD
    c_min, _, v_min, _ = seed_active_plan(reps=1, duration_seconds=1)
    resp_min = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c_min) | {"Idempotency-Key": "sr-min-load"},
        json={"mode": "soft_return", "base_plan_version_id": str(v_min), "break_days": 10, "rpe": 7},
    )
    assert resp_min.status_code == 201
    bm = resp_min.json()
    assert bm["status"] == "no_options"
    assert bm["soft_return"]["reason_codes"] == ["NO_ADJUSTABLE_LOAD"]
    assert bm["soft_return"]["changes"] == []


def test_soft_return_blocks_unsafe_validation_and_paused_confirm(training_env):
    client, session_factory, state, as_actor, seed_active_plan, default_context = training_env

    # 1. Conflict validation failure -> no_options with KNOWN_CONTRAINDICATION, review=None, options=[]
    c_conflict, _, v_conflict, _ = seed_active_plan()
    ctx = default_context(c_conflict)
    ctx["context_version"] = str(uuid4())
    ctx["answers"]["limitations_status"] = "declared"
    ctx["answers"]["limitation_iris"] = [LIMITATION_IRI]
    state["contexts"][c_conflict] = ctx
    state["known_conflicts"][SQUATS_IRI] = [LIMITATION_IRI]

    conflict_resp = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c_conflict) | {"Idempotency-Key": "sr-conflict"},
        json={"mode": "soft_return", "base_plan_version_id": str(v_conflict), "break_days": 10, "rpe": 7},
    )
    assert conflict_resp.status_code == 201, conflict_resp.text
    conflict_body = conflict_resp.json()
    assert conflict_body["status"] == "no_options"
    assert conflict_body["review"] is None
    assert conflict_body["options"] == []
    assert "KNOWN_CONTRAINDICATION" in conflict_body["soft_return"]["reason_codes"]
    assert conflict_body["soft_return"]["changes"] == []

    # 1b. not_eligible validation failure (SESSION_TIME_LIMIT_EXCEEDED) -> no_options, review=None, options=[]
    c_inelig, _, v_inelig, _ = seed_active_plan()
    ctx_inelig = default_context(c_inelig)
    ctx_inelig["answers"]["max_session_minutes"] = 10
    state["contexts"][c_inelig] = ctx_inelig
    inelig_resp = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c_inelig) | {"Idempotency-Key": "sr-not-eligible"},
        json={"mode": "soft_return", "base_plan_version_id": str(v_inelig), "break_days": 10, "rpe": 7},
    )
    assert inelig_resp.status_code == 201, inelig_resp.text
    inelig_body = inelig_resp.json()
    assert inelig_body["status"] == "no_options"
    assert inelig_body["review"] is None
    assert inelig_body["options"] == []
    assert "SESSION_TIME_LIMIT_EXCEEDED" in inelig_body["soft_return"]["reason_codes"]
    assert inelig_body["soft_return"]["changes"] == []

    # 2. Valid confirm publishes version_no=2 and supersedes v1
    state["known_conflicts"].clear()
    c_ok, plan_id, v1_id, _ = seed_active_plan(reps=10, duration_seconds=45)
    cookies_ok = as_actor(c_ok)
    draft_resp = client.post(
        "/api/v1/plans/requests",
        headers=cookies_ok | {"Idempotency-Key": "sr-ok-draft"},
        json={"mode": "soft_return", "base_plan_version_id": str(v1_id), "break_days": 10, "rpe": 7},
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft = draft_resp.json()
    option_id = draft["options"][0]["option_id"]

    # Mid-flight context change during confirm -> 409 STALE_OPTIONS (even without synthetic catalog!)
    def _mutate_context():
        changed = default_context(c_ok)
        changed["context_version"] = str(uuid4())
        changed["profile_version"] = str(uuid4())
        state["contexts"][c_ok] = changed

    state["on_evaluate_hook"] = _mutate_context
    stale_ctx_confirm = client.post(
        f"/api/v1/plans/requests/{draft['request_id']}/confirm",
        headers=cookies_ok | {"Idempotency-Key": "sr-confirm-stale-ctx"},
        json={"option_id": option_id, "base_plan_version_id": str(v1_id)},
    )
    state["on_evaluate_hook"] = None
    state["contexts"].pop(c_ok, None)
    assert stale_ctx_confirm.status_code == 409
    assert stale_ctx_confirm.json()["error"]["code"] == "STALE_OPTIONS"

    # Normal confirm succeeds -> v2 active, v1 superseded (also test competing draft fails confirm with 409 STALE_OPTIONS)
    competing_draft = client.post(
        "/api/v1/plans/requests",
        headers=cookies_ok | {"Idempotency-Key": "sr-ok-competing-draft"},
        json={"mode": "soft_return", "base_plan_version_id": str(v1_id), "break_days": 10, "rpe": 7},
    )
    assert competing_draft.status_code == 201
    competing = competing_draft.json()

    confirm_resp = client.post(
        f"/api/v1/plans/requests/{draft['request_id']}/confirm",
        headers=cookies_ok | {"Idempotency-Key": "sr-confirm-v2"},
        json={"option_id": option_id, "base_plan_version_id": str(v1_id)},
    )
    assert confirm_resp.status_code == 201, confirm_resp.text
    pub = confirm_resp.json()
    assert pub["plan_id"] == str(plan_id)
    assert pub["version_status"] == "active"
    assert pub["plan_version_id"] != str(v1_id)

    superseded_confirm = client.post(
        f"/api/v1/plans/requests/{competing['request_id']}/confirm",
        headers=cookies_ok | {"Idempotency-Key": "sr-confirm-superseded"},
        json={"option_id": competing["options"][0]["option_id"], "base_plan_version_id": str(v1_id)},
    )
    assert superseded_confirm.status_code == 409
    assert superseded_confirm.json()["error"]["code"] == "STALE_OPTIONS"

    # Foreign base_plan_version_id does not leak existence -> 404 NOT_FOUND
    foreign_resp = client.post(
        "/api/v1/plans/requests",
        headers=as_actor(c_conflict) | {"Idempotency-Key": "sr-foreign-version"},
        json={"mode": "soft_return", "base_plan_version_id": pub["plan_version_id"], "break_days": 10, "rpe": 7},
    )
    assert foreign_resp.status_code == 404

    with session_factory() as db:
        v1 = db.get(PlanVersion, v1_id)
        v2 = db.get(PlanVersion, UUID(pub["plan_version_id"]))
        assert v1.status == "superseded"
        assert v2.status == "active"
        assert v2.version_no == 2
        assert v2.previous_version_id == v1.id

    current = client.get("/api/v1/plans/current", headers=cookies_ok).json()["current"]
    assert current["version_no"] == 2
    assert current["version_status"] == "active"
    assert current["execution_allowed"] is True
    assert current["sessions"][0]["positions"][0]["prescription"]["reps"] == 7

    # Replay confirm returns 200
    replay_confirm = client.post(
        f"/api/v1/plans/requests/{draft['request_id']}/confirm",
        headers=cookies_ok | {"Idempotency-Key": "sr-confirm-v2"},
        json={"option_id": option_id, "base_plan_version_id": str(v1_id)},
    )
    assert replay_confirm.status_code == 200
    assert replay_confirm.json() == pub

    # Draft based on v2; pause v2 before confirm -> 409 STALE_OPTIONS
    stale_draft = client.post(
        "/api/v1/plans/requests",
        headers=cookies_ok | {"Idempotency-Key": "sr-new-base-v2"},
        json={"mode": "soft_return", "base_plan_version_id": pub["plan_version_id"], "break_days": 10, "rpe": 7},
    )
    assert stale_draft.status_code == 201
    v2_draft = stale_draft.json()

    # Superseded base (v1) -> 409 STALE_OPTIONS on new draft or unconfirmed v1 draft
    superseded_resp = client.post(
        "/api/v1/plans/requests",
        headers=cookies_ok | {"Idempotency-Key": "sr-superseded-base"},
        json={"mode": "soft_return", "base_plan_version_id": str(v1_id), "break_days": 10, "rpe": 7},
    )
    assert superseded_resp.status_code == 409
    assert superseded_resp.json()["error"]["code"] == "STALE_OPTIONS"

    # Pause v2 before confirm -> 409 STALE_OPTIONS
    with session_factory() as db:
        v2_row = db.get(PlanVersion, UUID(pub["plan_version_id"]))
        v2_row.status = "paused"
        db.commit()

    paused_confirm = client.post(
        f"/api/v1/plans/requests/{v2_draft['request_id']}/confirm",
        headers=cookies_ok | {"Idempotency-Key": "sr-confirm-paused"},
        json={"option_id": v2_draft["options"][0]["option_id"], "base_plan_version_id": pub["plan_version_id"]},
    )
    assert paused_confirm.status_code == 409
    assert paused_confirm.json()["error"]["code"] == "STALE_OPTIONS"


def test_mode_fields_invalid_rejects_break_days_or_rpe_on_other_modes(training_env):
    client, _, _, as_actor, seed_active_plan, _ = training_env
    client_id, _, ver_id, item_id = seed_active_plan()
    client_cookies = as_actor(client_id, "client")
    staff_cookies = as_actor(uuid4(), "staff", assigned=[client_id])

    bad_payloads = [
        {"mode": "new_plan", "break_days": 10},
        {"mode": "new_plan", "rpe": 7},
        {"mode": "replace_item", "base_plan_version_id": str(ver_id), "item_id": str(item_id), "break_days": 10},
        {"mode": "replace_item", "base_plan_version_id": str(ver_id), "item_id": str(item_id), "rpe": 7},
        {"mode": "adjust_load", "base_plan_version_id": str(ver_id), "workout_id": str(uuid4()), "break_days": 10},
        {"mode": "adjust_load", "base_plan_version_id": str(ver_id), "workout_id": str(uuid4()), "rpe": 7},
        {"mode": "soft_return"},
        {"mode": "soft_return", "base_plan_version_id": str(ver_id), "item_id": str(item_id)},
        {"mode": "soft_return", "base_plan_version_id": str(ver_id), "workout_id": str(uuid4())},
    ]

    for index, payload in enumerate(bad_payloads):
        resp = client.post(
            "/api/v1/plans/requests",
            headers=client_cookies | {"Idempotency-Key": f"bad-mode-{index}"},
            json=payload,
        )
        assert resp.status_code == 422, f"{payload} -> {resp.text}"
        assert resp.json()["error"]["code"] == "MODE_FIELDS_INVALID"

    staff_resp = client.post(
        f"/api/v1/staff/training/clients/{client_id}/plan-requests",
        headers=staff_cookies | {"Idempotency-Key": "staff-soft-return-forbidden"},
        json={"mode": "soft_return", "base_plan_version_id": str(ver_id), "break_days": 10, "rpe": 7},
    )
    assert staff_resp.status_code == 422
    assert staff_resp.json()["error"]["code"] == "MODE_FIELDS_INVALID"


def test_mamdani_boundaries_and_missing_rpe(training_env):
    from backend.training.mamdani import (
        BREAK_TERMS,
        MAMDANI_MODEL_VERSION,
        MAMDANI_RULES,
        OUTPUT_TERMS,
        RPE_TERMS,
        evaluate_mamdani,
    )
    from backend.training.soft_return import DEFAULT_NEUTRAL_RPE, resolve_rpe

    # Educational versioned parameter contract
    assert MAMDANI_MODEL_VERSION == "mamdani_v1_rule_based"
    assert set(RPE_TERMS) == {"low", "medium", "high"}
    assert set(BREAK_TERMS) == {"regular", "moderate", "long"}
    assert set(OUTPUT_TERMS) == {"strong_reduction", "moderate_reduction", "maintain", "light_progression"}
    assert len(MAMDANI_RULES) == 9

    # Extreme domain boundaries and clamping
    min_load = evaluate_mamdani(rpe=10, break_days=30)
    max_load = evaluate_mamdani(rpe=1, break_days=0)
    clamped = evaluate_mamdani(rpe=10, break_days=120)
    assert 0.50 <= min_load.k_load < 0.70
    assert 1.00 < max_load.k_load <= 1.10
    assert clamped.effective_break_days == 30
    assert clamped.k_load == min_load.k_load

    # Missing RPE falls back to neutral RPE=5 (no workout or workout with rpe=None)
    _, session_factory, _, _, seed_active_plan, _ = training_env
    now = utc_now()
    client_id, _, ver_id, _ = seed_active_plan()
    with session_factory() as db:
        assert resolve_rpe(db, client_id, ver_id, None, now) == (DEFAULT_NEUTRAL_RPE, "default_neutral")
        sess_row = db.scalar(select(PlanSessionRow).where(PlanSessionRow.plan_version_id == ver_id))
        db.add(
            WorkoutSession(
                id=uuid4(),
                client_id=client_id,
                plan_version_id=ver_id,
                plan_session_id=sess_row.id,
                started_at=now - timedelta(days=2),
                rpe=None,
                high_fatigue=None,
            )
        )
        db.commit()
        assert resolve_rpe(db, client_id, ver_id, None, now) == (DEFAULT_NEUTRAL_RPE, "default_neutral")

