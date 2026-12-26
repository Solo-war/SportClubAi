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
    assert json.loads((tmp_path / "a").read_text())["generator_version"] == "synthetic-generator-2"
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


def legacy_document():
    return json.loads((Path(__file__).resolve().parents[2] / "tests/fixtures/ml-demo-v1-manifest.json").read_text())


def test_seed_v1_manifest_replay_after_new_fixtures(tmp_path, monkeypatch):
    from backend.demo.seed_ml_clients import Manifest, _signature

    monkeypatch.setenv("SERVICE_KEY", uuid4().hex)
    old = legacy_document()
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({**old, "signature": _signature(old)}))
    manifest = Manifest.load(path)
    assert manifest.generator_version is None
    manifest.save(path)
    saved = json.loads(path.read_text())
    assert saved.pop("signature") == _signature(old)
    assert saved == old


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

    def compose(*args, fail=False, demo_password=None):
        run_env = {**env, "ML_DEMO_PASSWORD": demo_password} if demo_password else env
        result = subprocess.run(
            ["docker", "compose", "-p", project, "-f", "compose.yaml", "-f", str(overrides), *args],
            env=run_env, cwd=root, text=True, capture_output=True,
        )
        assert run_env["ML_DEMO_PASSWORD"] not in result.stdout + result.stderr
        if fail:
            assert result.returncode != 0
            return result.stderr
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    try:
        compose("up", "-d", "--wait", "--build", "clients", "catalog", "training", "engagement")
        yield compose
    finally:
        compose("--profile", "demo", "down", "-v")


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
        (id, name, status, channels, subject_template, body_template, owner_id, scope)
        VALUES (gen_random_uuid(),'test','active','["inbox"]','subject','body',gen_random_uuid(),'club')""")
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
    manifest = json.loads(compose("exec", "-T", "clients", "cat", "/seed/demo.json"))
    assert manifest["generator_version"] == "synthetic-generator-2"
    answers = [client["answers"] for client in manifest["clients"]]
    assert {a["sessions_per_week"] for a in answers} == {1, 2, 3}
    assert len({tuple(a["limitation_iris"]) for a in answers}) >= 3
    assert {e for a in answers for e in a["available_equipment_ids"]} == {"synthetic_mat", "synthetic_band"}
    sessions = sum(a["sessions_per_week"] for a in answers)
    assert sql("training", """SELECT count(DISTINCT p.client_id), count(DISTINCT v.status),
        count(DISTINCT s.id) FROM plans p JOIN plan_versions v ON p.current_version_id=v.id
        JOIN plan_sessions s ON s.plan_version_id=v.id JOIN plan_items i ON i.plan_session_id=s.id
        JOIN plan_execution_checks chk ON chk.plan_version_id=v.id
        WHERE (v.status='active')=(chk.result='passed')""") == f"100|2|{sessions}"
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


@pytest.mark.skipif(os.getenv("RUN_ML_SEED_TEST") != "1", reason="requires disposable Compose project")
def test_live_seed_legacy_manifest(isolated_compose):
    compose = isolated_compose
    old = legacy_document()
    compose("exec", "-T", "engagement", "python", "-c", """
import json, sys
from pathlib import Path
from backend.demo.seed_ml_clients import _signature
old = json.loads(sys.argv[1])
Path('/seed/demo.json').write_text(json.dumps({**old, 'signature': _signature(old)}))
""", json.dumps(old))
    compose("exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "clients", "-d", "clients_db", "-c",
            "INSERT INTO clients (id, username, role, password_hash) VALUES (gen_random_uuid(),'coach','staff','coach-existing')")
    for _ in range(2):
        for module, service, args in (
            ("demo", "engagement", ["--count", "1"]), ("clients", "clients", []),
            ("training", "training", []), ("engagement", "engagement", []), ("training", "training", ["--ack"]),
        ):
            compose("exec", "-T", "-e", "ML_DEMO_SEED=1", "-e", "ML_DEMO_PASSWORD", service, "python", "-m",
                    f"backend.{module}.seed_ml_clients", "--manifest", "/seed/demo.json", *args)
        saved = json.loads(compose("exec", "-T", "clients", "cat", "/seed/demo.json"))
        assert saved["clients"] == old["clients"]
        assert saved["as_of"] == old["as_of"] and saved["ingested"]
        assert "generator_version" not in saved
    assert compose("exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "training", "-d", "training_db", "-Atc",
                   "SELECT result, checked_input_versions->>'catalog_version' FROM plan_execution_checks") == "passed|demo-synthetic-5"
    assert compose("exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "training", "-d", "training_db", "-Atc",
                   "SELECT count(*) FROM visits") == str(len(old["clients"][0]["visits"]))


@pytest.mark.skipif(os.getenv("RUN_ML_SEED_TEST") != "1", reason="requires disposable Compose project")
def test_restart_next_day_reuses_manifest(isolated_compose):
    compose = isolated_compose

    def clients_sql(query):
        return compose("exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "clients",
                       "-d", "clients_db", "-Atc", query)

    def init(day, *, build=False, overrides=(), **kwargs):
        code = f"""
from datetime import datetime
from backend.demo import init_demo

class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz):
        return cls(2026, 12, {day}, tzinfo=tz)

init_demo.datetime = FrozenDatetime
init_demo.main()
"""
        build_args = ["--build"] if build else []
        return compose("--profile", "demo", "run", "--rm", "--no-deps", *build_args,
                       "-e", "SEED_COUNT=2", "-e", "OPENBLAS_NUM_THREADS=1", "-e", "OMP_NUM_THREADS=1",
                       *overrides, "demo-init", "python", "-c", code, **kwargs)

    def read_state(command, *args):
        return compose("--profile", "demo", "run", "--rm", "--no-deps", "demo-init", command, *args)

    def snapshot():
        return clients_sql("""SELECT c.id,c.username,c.password_hash,r.created_at,r.answers FROM clients c
            LEFT JOIN questionnaire_revisions r ON r.client_id=c.id ORDER BY c.username,r.revision_no""")

    clients_sql("""INSERT INTO clients (id,username,role,password_hash) VALUES
        (gen_random_uuid(),'demo','client','demo-existing'),
        (gen_random_uuid(),'coach','staff','coach-existing'),
        (gen_random_uuid(),'ml-demo-001','client','occupied');
        INSERT INTO questionnaire_revisions (id,client_id,revision_no,state,answers)
        SELECT gen_random_uuid(),id,1,'draft','{"goal_code":"existing"}' FROM clients WHERE username='demo'""")
    old_accounts = snapshot()
    collision = init(14, build=True, fail=True)
    assert "ml-demo-001" in collision and "восстанов" in collision.lower()
    assert snapshot() == old_accounts
    read_state("test", "!", "-e", "/demo-state/manifest.json")
    clients_sql("DELETE FROM clients WHERE username='ml-demo-001'")

    first_password = uuid4().hex
    init(14, demo_password=first_password)
    before = snapshot()
    assert len(before.splitlines()) == 4
    assert "coach-existing" in before and "demo-existing" in before and '"goal_code": "existing"' in before
    manifest_path = "/demo-state/manifest.json"
    manifest_json = read_state("cat", manifest_path)
    manifest = json.loads(manifest_json)
    assert manifest["as_of"] == "2026-12-14T00:00:00Z"
    assert manifest["ingested"] is True
    assert first_password not in manifest_json
    pointer_path = "/ml-models/active.json"
    pointer = json.loads(read_state("cat", pointer_path))
    generation = f"/ml-models/generations/{pointer['generation_id']}"
    artifacts = [pointer_path, *[f"{generation}/{name}.json" for name in ("behavior", "risk", "replacement", "metrics")]]
    models_before = read_state("sha256sum", *artifacts)
    model_inodes = read_state("stat", "-c", "%i", *artifacts)

    second_password = uuid4().hex
    init(15, demo_password=second_password)
    assert snapshot() == before
    assert read_state("cat", manifest_path) == manifest_json
    assert read_state("sha256sum", *artifacts) == models_before
    assert read_state("stat", "-c", "%i", *artifacts) == model_inodes
    assert second_password not in read_state("cat", manifest_path)

    for override, reason in (("SERVICE_KEY=" + uuid4().hex, "SERVICE_KEY"),
                             ("SEED_COUNT=1", "параметр"), ("SEED_SEED=42", "параметр")):
        assert reason in init(15, overrides=("-e", override), fail=True)
        assert snapshot() == before
        assert read_state("cat", manifest_path) == manifest_json
        assert read_state("sha256sum", *artifacts) == models_before

    # Manual training publishes a different complete generation; the previous one can be restored.
    read_state("python", "-m", "backend.ml.train", "--output", "/ml-models", "--seed", "43", "--clients", "100")
    replacement_pointer = json.loads(read_state("cat", pointer_path))
    assert replacement_pointer["generation_id"] != pointer["generation_id"]
    assert read_state("sha256sum", *artifacts[1:]) == "\n".join(models_before.splitlines()[1:])
    read_state("python", "-c", """
import json, os, sys
from pathlib import Path
root = Path('/ml-models')
rollback = root / 'rollback.json'
rollback.write_text(json.dumps(json.loads(sys.argv[1]), sort_keys=True))
os.replace(rollback, root / 'active.json')
""", json.dumps(pointer))
    assert json.loads(read_state("cat", pointer_path)) == pointer

    def prediction_status():
        return json.loads(compose("exec", "-T", "engagement", "python", "-c", """
import json
from datetime import datetime
from sqlalchemy import select
from backend.engagement.db import Session
from backend.engagement.models import ActivitySummary
from backend.engagement.ml_predictions import predict_staff_batch
with Session() as db:
    ids = list(db.scalars(select(ActivitySummary.client_id)))
results = predict_staff_batch(ids, datetime.fromisoformat('2026-12-14T00:00:00+00:00'))
print(json.dumps([[p.cluster.status, p.risk.status] for p in results.values()]))
"""))

    assert ["ready", "ready"] in prediction_status()
    risk = f"{generation}/risk.json"
    read_state("cp", risk, risk + ".backup")
    try:
        read_state("python", "-c", "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('{}')", risk)
        status = prediction_status()
        assert ["ready", "model_unavailable"] in status
        assert all(risk_status != "ready" for _, risk_status in status)
        assert "replacement-synthetic-" in compose("exec", "-T", "training", "python", "-m", "backend.demo.init_demo",
                                                     "--check-models", "training")
    finally:
        read_state("mv", risk + ".backup", risk)
    assert ["ready", "ready"] in prediction_status()

    # A previous installation can have a valid four-feature replacement model.
    read_state("python", "-c", """
import json
import shutil
from pathlib import Path
root = Path('/ml-models')
pointer = root / 'active.json'
generation = root / 'generations' / json.loads(pointer.read_text())['generation_id']
for artifact in generation.glob('*.json'):
    shutil.copyfile(artifact, root / artifact.name)
pointer.rename(root / 'saved-active.json')
path = root / 'replacement.json'
model = json.loads(path.read_text())
assert model['schema_version'] == 3
model.update(schema_version=1, model_version='replacement-synthetic-v1')
for field in ('feature_names', 'mean', 'scale', 'impute', 'coef'):
    model[field] = model[field][:4]
path.write_text(json.dumps(model))
""")
    artifacts = [f"/ml-models/{name}.json" for name in ("behavior", "risk", "replacement", "metrics")]
    legacy_models = read_state("sha256sum", *artifacts)
    model_inodes = read_state("stat", "-c", "%i", *artifacts)
    init(15)
    assert read_state("sha256sum", *artifacts) == legacy_models
    assert read_state("stat", "-c", "%i", *artifacts) == model_inodes
    read_state("test", "!", "-e", pointer_path)
    assert "резервная сортировка" in compose("exec", "-T", "training", "python", "-m", "backend.demo.init_demo",
                                 "--check-models", "training")
    assert snapshot() == before

    read_state("mv", manifest_path, manifest_path + ".backup")
    assert "восстанов" in init(15, fail=True).lower()
    assert snapshot() == before
    read_state("test", "!", "-e", manifest_path)
    assert read_state("cat", manifest_path + ".backup") == manifest_json
    assert read_state("sha256sum", *artifacts) == legacy_models
