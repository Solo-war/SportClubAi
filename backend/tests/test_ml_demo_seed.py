"""Set RUN_ML_SEED_TEST=1 to run the full workflow on a fresh, disposable Compose project."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest


def test_seed_reconstructs_manifest_for_same_utc_day(tmp_path):
    from sqlalchemy import create_engine
    from backend.engagement.models import Campaign

    url = f"sqlite:///{tmp_path / 'empty.db'}"
    Campaign.__table__.create(create_engine(url))
    env = {**os.environ, "ML_DEMO_SEED": "1", "SERVICE_KEY": uuid4().hex, "ENGAGEMENT_DATABASE_URL": url}

    def generate(name, day):
        return subprocess.run(
            [sys.executable, "-m", "backend.demo.seed_ml_clients", "--count", "2",
             "--manifest", str(tmp_path / name), "--as-of", day],
            env=env, text=True, capture_output=True,
        )

    for path in ("a", "b"):
        result = generate(path, "2025-01-01")
        assert result.returncode == 0, result.stderr
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert generate("a", "2025-01-02").returncode != 0
    assert generate("c", "9999-12-31").returncode != 0
    assert not (tmp_path / "c").exists()


def test_manifest_rejects_modified_identity_or_ack(tmp_path, monkeypatch):
    from backend.demo.seed_ml_clients import Manifest
    from backend.ml.synthetic import make_dataset

    monkeypatch.setenv("SERVICE_KEY", uuid4().hex)
    password = uuid4().hex
    monkeypatch.setenv("ML_DEMO_PASSWORD", password)
    day = datetime(2026, 12, 15, tzinfo=UTC)
    data = make_dataset(20261215, 2, day, namespace="demo")
    manifest = Manifest(seed=20261215, clients=data.clients, as_of=day)
    path = tmp_path / "manifest.json"
    manifest.save(path)
    assert password not in path.read_text()
    assert Manifest.load(path) == manifest
    for field in ("coach_id", "ingested"):
        manifest.save(path)
        document = json.loads(path.read_text())
        document[field] = str(uuid4()) if field == "coach_id" else True
        path.write_text(json.dumps(document))
        with pytest.raises(SystemExit):
            Manifest.load(path)


@pytest.mark.parametrize("module", ["demo", "clients", "training", "engagement"])
def test_seed_requires_opt_in_before_opening_database(module):
    result = subprocess.run(
        [sys.executable, "-m", f"backend.{module}.seed_ml_clients", "--manifest", "/missing"],
        env={**os.environ, "ML_DEMO_SEED": "0"}, text=True, capture_output=True,
    )
    assert result.returncode != 0
    assert "ML_DEMO_SEED=1" in result.stderr


@pytest.fixture
def isolated_compose(tmp_path):
    project = "sportclubai-ml-seed-test-" + uuid4().hex[:12]
    env = {
        **os.environ, "POSTGRES_PASSWORD": uuid4().hex, "TRAINING_DB_PASSWORD": uuid4().hex,
        "ENGAGEMENT_DB_PASSWORD": uuid4().hex, "SERVICE_KEY": uuid4().hex,
        "PLAN_CATALOG_SOURCE": "synthetic", "MAILPIT_PORT": "0", "ML_DEMO_PASSWORD": uuid4().hex,
    }
    overrides = tmp_path / "overrides.json"
    overrides.write_text(json.dumps({
        "services": {service: {"volumes": ["manifest:/seed"]} for service in ("clients", "training", "engagement")},
        "volumes": {"manifest": {}},
    }))
    root = Path(__file__).resolve().parents[2]

    def compose(*args, fail=False):
        result = subprocess.run(
            ["docker", "compose", "-p", project, "-f", "compose.yaml", "-f", str(overrides), *args],
            env=env, cwd=root, text=True, capture_output=True,
        )
        assert env["ML_DEMO_PASSWORD"] not in result.stdout + result.stderr
        if fail:
            assert result.returncode != 0
            return result.stderr
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    try:
        compose("up", "-d", "--wait", "--build", "clients", "catalog", "training", "engagement")
        yield compose
    finally:
        compose("down", "-v")


@pytest.mark.skipif(os.getenv("RUN_ML_SEED_TEST") != "1", reason="requires disposable Compose project")
def test_seed_100_replay_conflicts_and_no_notifications(isolated_compose):
    compose = isolated_compose

    def sql(service, query):
        return compose("exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1",
                       "-U", service, "-d", f"{service}_db", "-Atc", query)

    def seed(module, *args, fail=False):
        service = "engagement" if module == "demo" else module
        password = ["-e", "ML_DEMO_PASSWORD"] if service == "clients" else []
        return compose("exec", "-T", "-e", "ML_DEMO_SEED=1", *password, service, "python", "-m",
                       f"backend.{module}.seed_ml_clients", "--manifest", "/seed/demo.json", *args, fail=fail)

    def prepare():
        return seed("demo", "--seed", "20261215", "--count", "100")

    sql("engagement", """INSERT INTO campaigns
        (id, name, status, channels, subject_template, body_template)
        VALUES (gen_random_uuid(),'test','active','["inbox"]','subject','body')""")
    assert "кампан" in seed("demo", "--seed", "20261215", "--count", "100", fail=True).lower()
    assert sql("engagement", "SELECT status FROM campaigns") == "active"
    sql("engagement", "UPDATE campaigns SET status='paused'")
    prepare()
    assert "coach" in seed("clients", fail=True)
    sql("clients", """INSERT INTO clients (id, username, role, password_hash) VALUES
        (gen_random_uuid(),'demo','client','demo-existing'),
        (gen_random_uuid(),'coach','staff','coach-existing'),
        (gen_random_uuid(),'ml-demo-001','client','occupied');
        INSERT INTO questionnaire_revisions (id,client_id,revision_no,state,answers)
        SELECT gen_random_uuid(),id,1,'draft','{"goal_code":"existing"}' FROM clients WHERE username='demo'""")
    assert "ml-demo-001" in seed("clients", fail=True)
    assert sql("clients", "SELECT count(*) FROM clients") == "3"
    cid = json.loads(compose("exec", "-T", "clients", "cat", "/seed/demo.json"))["clients"][0]["client_id"]
    sql("clients", f"UPDATE clients SET username='occupied',id='{cid}' WHERE username='ml-demo-001'")
    assert "UUID" in seed("clients", fail=True)
    assert sql("clients", "SELECT password_hash FROM clients WHERE username='occupied'") == "occupied"
    sql("clients", "DELETE FROM clients WHERE username='occupied'")
    print(seed("clients"))
    seed("training")
    assert "Engagement" in seed("training", "--ack", fail=True)
    sql("engagement", "UPDATE campaigns SET status='active'")
    assert "кампан" in seed("engagement", fail=True).lower()
    sql("engagement", "UPDATE campaigns SET status='paused'")
    assert sql("training", "SELECT count(*) FROM outbox_events WHERE delivered_at IS NOT NULL") == "0"
    assert sql("engagement", "SELECT count(*) FROM processed_events") == "0"

    # Restart at the beginning after interruption between local commits.
    for _ in range(2):
        prepare()
        seed("clients")
        seed("training")
        seed("engagement")
        seed("training", "--ack")

    assert sql("clients", """SELECT count(*), count(DISTINCT split_part(c.password_hash,':',1)),
        count(DISTINCT p.training_level), count(DISTINCT r.answers->>'limitations_status')
        FROM clients c JOIN staff_client_access a ON c.id=a.client_id
        JOIN clients coach ON coach.id=a.staff_id AND coach.username='coach'
        JOIN client_plan_context ctx ON ctx.client_id=c.id
        JOIN questionnaire_revisions r ON r.id=ctx.completed_revision_id AND r.client_id=c.id
        JOIN training_profiles p ON p.id=ctx.profile_id AND p.questionnaire_revision_id=r.id
        WHERE c.role='client' AND r.state='completed'""") == "100|100|3|2"
    assert sql("clients", """SELECT c.password_hash,r.answers->>'goal_code' FROM clients c
        JOIN questionnaire_revisions r ON r.client_id=c.id WHERE c.username='demo'""") == "demo-existing|existing"
    assert sql("training", """SELECT count(DISTINCT p.client_id), count(DISTINCT v.status),
        count(DISTINCT s.id) FROM plans p JOIN plan_versions v ON p.current_version_id=v.id
        JOIN plan_sessions s ON s.plan_version_id=v.id JOIN plan_items i ON i.plan_session_id=s.id
        JOIN plan_execution_checks chk ON chk.plan_version_id=v.id
        WHERE (v.status='active')=(chk.result='passed')""") == "100|2|200"
    assert sql("training", """SELECT count(DISTINCT w.rpe)>1 AND count(*)=(
        SELECT count(*) FROM workout_sessions) FROM workout_sessions w
        JOIN plan_sessions s ON s.id=w.plan_session_id AND s.plan_version_id=w.plan_version_id
        JOIN exercise_results r ON r.workout_id=w.id
        JOIN plan_items i ON i.id=r.item_id AND i.plan_session_id=s.id""") == "t"
    visits = sql("training", "SELECT count(*) FROM visits")
    assert int(visits) > 100
    assert sql("training", "SELECT count(*) FROM outbox_events WHERE delivered_at IS NOT NULL") == visits
    assert sql("engagement", "SELECT count(*) FROM processed_events") == visits
    assert sql("engagement", "SELECT count(*) FROM delivery_preferences WHERE NOT email_enabled AND NOT inbox_enabled") == "100"
    assert sql("engagement", "SELECT count(*) FROM messages") == "0"
    assert sql("engagement", "SELECT count(*) FROM delivery_attempts") == "0"
    assert sql("training", "SELECT client_id,max(visited_at) FROM visits GROUP BY client_id ORDER BY client_id") == sql(
        "engagement", "SELECT client_id,last_visited_at FROM activity_summaries ORDER BY client_id")
