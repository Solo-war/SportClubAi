import json
import os
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import pytest


ROOT = Path(__file__).resolve().parents[2]


def test_source_check_reports_rejected_service_key(monkeypatch):
    import httpx
    from backend.demo import init_demo

    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    monkeypatch.setenv("CATALOG_URL", "http://catalog")
    monkeypatch.setenv("TRAINING_URL", "http://training")
    monkeypatch.setenv("SERVICE_KEY", "test-key")
    monkeypatch.delenv("OWL_EDUCATIONAL_PROFILE", raising=False)

    def get(url, **kwargs):
        request = httpx.Request("GET", url)
        if "catalog" in url:
            return httpx.Response(200, json={"status": "ready", "source": "synthetic"}, request=request)
        return httpx.Response(403, request=request)

    monkeypatch.setattr(init_demo.httpx, "get", get)
    with pytest.raises(SystemExit, match="SERVICE_KEY"):
        init_demo._require_synthetic_sources()


@pytest.mark.parametrize("replay", [False, True], ids=["fresh-db", "replay"])
@pytest.mark.parametrize("source_issue", ["initializer-owl", "catalog-owl", "training-owl", "training-offline",
                                          "invalid-catalog"])
def test_initializer_checks_live_sources_before_writing(tmp_path, monkeypatch, fixtures, replay, source_issue):
    from datetime import UTC, datetime

    import httpx
    from sqlalchemy import JSON, MetaData, create_engine, select
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("ML_DEMO_SEED", "1")
    monkeypatch.setenv("ML_DEMO_PASSWORD", uuid4().hex)
    monkeypatch.setenv("SERVICE_KEY", uuid4().hex)
    monkeypatch.setenv("SEED_COUNT", "1")
    monkeypatch.setenv("SEED_SEED", "20261215")
    monkeypatch.setenv("CATALOG_URL", "http://catalog")
    monkeypatch.setenv("TRAINING_URL", "http://training")
    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "" if source_issue == "initializer-owl" else "synthetic")
    monkeypatch.delenv("OWL_EDUCATIONAL_PROFILE", raising=False)

    from backend.clients import db as clients_db
    from backend.clients.auth import Client, StaffClientAccess
    from backend.clients.input_provenance import InputProvenance
    from backend.clients.questionnaire_models import Context, Profile, Revision
    from backend.demo import init_demo
    from backend.engagement import db as engagement_db
    from backend.engagement.models import Campaign

    engine = create_engine("sqlite://")
    metadata = MetaData()
    for model in (Client, StaffClientAccess, Context, Profile, Revision, InputProvenance):
        table = model.__table__.to_metadata(metadata)
        for column in table.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    metadata.create_all(engine)
    Campaign.__table__.create(engine)

    session = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(clients_db, "Session", session)
    monkeypatch.setattr(engagement_db, "Session", session)
    path = tmp_path / "manifest.json"
    monkeypatch.setattr(init_demo, "MANIFEST_PATH", path)
    if replay:
        day = datetime(2026, 12, 15, tzinfo=UTC)
        data = init_demo.make_dataset(20261215, 1, day, namespace="demo")
        coach_id = uuid4()
        with session.begin() as db:
            db.add(Client(id=coach_id, username="coach", role="staff", password_hash="existing"))
        init_demo.Manifest(seed=20261215, as_of=day, clients=data.clients, coach_id=coach_id).save(path)

    def accounts():
        with session() as db:
            return db.execute(select(Client.id, Client.username, Client.password_hash)).all()

    def service(request):
        if request.url == "http://catalog/internal/v1/catalog/form-references":
            return httpx.Response(200, json=fixtures["synthetic_catalog"]["form_references"])
        if request.url == "http://catalog/health/ready":
            if source_issue == "catalog-owl":
                return httpx.Response(200, json={"status": "ready", "ontology_version": "v2.2",
                                                 "catalog_version": "versioned-owl"})
            if source_issue == "invalid-catalog":
                return httpx.Response(200, json=[{"status": "ready", "source": "synthetic"}])
            return httpx.Response(200, json={"status": "ready", "source": "synthetic"})
        assert request.url == "http://training/internal/v1/training/plan-source"
        assert request.headers["X-Service-Key"] == os.environ["SERVICE_KEY"]
        if source_issue == "training-offline":
            raise httpx.ConnectError("unavailable")
        return httpx.Response(200, json={"source": "owl" if source_issue == "training-owl" else "synthetic"})

    def stop_children(*args):
        raise SystemExit("Training seed invoked with an invalid source")

    before_accounts = accounts()
    before_manifest = path.read_bytes() if replay else None
    with httpx.Client(transport=httpx.MockTransport(service)) as client:
        monkeypatch.setattr(init_demo.httpx, "get",
                            lambda url, *, trust_env=False, **kwargs: client.get(url, **kwargs))
        monkeypatch.setattr(init_demo, "_run", stop_children)
        with pytest.raises(SystemExit) as result:
            init_demo.main()

    assert accounts() == before_accounts
    assert (path.read_bytes() if path.exists() else None) == before_manifest
    assert not path.with_suffix(".lock").exists()
    assert "synthetic" in str(result.value)
    engine.dispose()


@pytest.mark.parametrize(("configured", "expected"), [("synthetic", "synthetic"), ("", "owl")])
def test_training_plan_source_is_internal(monkeypatch, configured, expected):
    from fastapi.testclient import TestClient

    from backend.common import internal_headers
    from backend.training.main import app

    monkeypatch.setenv("SERVICE_KEY", uuid4().hex)
    monkeypatch.setenv("PLAN_CATALOG_SOURCE", configured)
    for name in ("OWL_EDUCATIONAL_PROFILE", "TRAINING_TEMPLATE_PATH", "ENGAGEMENT_URL"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as client:
        url = "/internal/v1/training/plan-source"
        assert client.get(url).status_code == 403
        response = client.get(url, headers=internal_headers())
        assert response.status_code == 200
        assert response.json() == {"source": expected}


@pytest.mark.parametrize("schema_version", [1, 2])
def test_existing_legacy_replacement_model_is_preserved(tmp_path, schema_version):
    from datetime import UTC, datetime
    from backend.ml.train import train_models
    from backend.demo.init_demo import _ensure_models

    as_of = datetime(2026, 12, 15, tzinfo=UTC)
    train_models(tmp_path, seed=42, as_of=as_of, n_clients=100)
    _ensure_models(tmp_path, as_of)
    generation = tmp_path / 'generations' / json.loads((tmp_path / 'active.json').read_text())['generation_id']
    legacy = tmp_path / 'legacy'
    legacy.mkdir()
    for artifact in generation.glob('*.json'):
        (legacy / artifact.name).write_bytes(artifact.read_bytes())
    path = legacy / 'replacement.json'
    model = json.loads(path.read_text())
    model['schema_version'] = schema_version
    model['model_version'] = f'replacement-synthetic-v{schema_version}'
    if schema_version == 1:
        for key in ('feature_names', 'impute', 'mean', 'scale', 'coef'):
            model[key] = model[key][:-1]
    path.write_text(json.dumps(model))
    before = path.read_bytes()
    _ensure_models(legacy, as_of)
    assert path.read_bytes() == before
    assert not (legacy / 'active.json').exists()


@pytest.fixture
def compose_stub(tmp_path):
    docker = tmp_path / "docker"
    docker.write_text(f"#!{sys.executable}\n" + '''
import json
import os
import sys
from pathlib import Path
from time import monotonic, sleep

args = sys.argv[1:]
assert args[:3] == ["compose", "--env-file", os.environ["TEST_ENV_FILE"]], args
commands = {"up", "run", "exec"}
command = next(iter(arg for arg in args if arg in commands))
with open(os.environ["TEST_COMPOSE_LOG"], "a") as log:
    log.write(json.dumps(args[args.index(command):]) + "\\n")
if command == "run":
    deadline = monotonic() + 10
    while not Path(os.environ["TEST_RELEASE_INIT"]).exists():
        if monotonic() >= deadline:
            sys.exit(99)
        sleep(0.01)
    sys.exit(int(os.environ["TEST_INIT_STATUS"]))
if command == "exec" and "engagement" in args:
    sys.exit(int(os.environ.get("TEST_MODEL_STATUS", "0")))
''')
    docker.chmod(0o755)
    dotenv = tmp_path / "demo settings.env"
    dotenv.write_text("PLAN_CATALOG_SOURCE=synthetic\n")
    log = tmp_path / "compose.log"
    release = tmp_path / "release"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "TEST_ENV_FILE": str(dotenv),
        "TEST_COMPOSE_LOG": str(log),
        "TEST_RELEASE_INIT": str(release),
        "ML_DEMO_PASSWORD": uuid4().hex,
    }

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return ["sh", str(ROOT / "scripts" / "start-demo.sh"), str(dotenv)], env, release, calls


@pytest.mark.parametrize("init_status", [0, 1])
def test_start_waits_for_initializer_and_propagates_failure(compose_stub, init_status):
    command, env, release, calls = compose_stub
    env["TEST_INIT_STATUS"] = str(init_status)
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
        try:
            deadline = monotonic() + 5
            while process.poll() is None and len(calls()) < 2 and monotonic() < deadline:
                sleep(0.01)
            before_release = calls()
            waiting_for_init = process.poll() is None
        finally:
            release.touch()
            stdout, stderr = process.communicate(timeout=10)

    assert len(before_release) == 2, stderr
    assert before_release[0] == ["up", "-d", "--build", "--wait"]
    assert before_release[1][:3] == ["run", "--rm", "--no-deps"]
    assert before_release[1][-1] == "demo-init"
    assert waiting_for_init
    assert env["ML_DEMO_PASSWORD"] not in stdout + stderr + repr(calls())
    if init_status:
        assert process.returncode == init_status
        assert len(calls()) == 2
    else:
        assert process.returncode == 0, stderr
        assert calls()[2] == ["up", "-d", "--force-recreate", "--no-deps", "--wait", "training", "engagement"]
        assert [call[:3] for call in calls()[3:]] == [["exec", "-T", "training"], ["exec", "-T", "engagement"]]


def test_start_reports_unavailable_models(compose_stub):
    command, env, release, calls = compose_stub
    env.update(TEST_INIT_STATUS="0", TEST_MODEL_STATUS="1")
    release.touch()
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
    assert calls() and calls()[-1][:3] == ["exec", "-T", "engagement"], result.stderr
    assert result.returncode != 0


def test_replay_does_not_replace_existing_models(tmp_path):
    from datetime import UTC, datetime, timedelta
    from backend.ml.train import train_models
    from backend.demo.init_demo import _ensure_models

    as_of = datetime(2026, 12, 15, tzinfo=UTC)
    train_models(tmp_path, seed=42, as_of=as_of, n_clients=100)
    pointer = (tmp_path / 'active.json').read_bytes()
    before = {path.relative_to(tmp_path): (path.read_bytes(), path.stat().st_ino)
              for path in tmp_path.rglob('*.json')}
    _ensure_models(tmp_path, as_of + timedelta(days=1))
    assert (tmp_path / 'active.json').read_bytes() == pointer
    assert {path.relative_to(tmp_path): (path.read_bytes(), path.stat().st_ino)
            for path in tmp_path.rglob('*.json')} == before
    risk = tmp_path / 'generations' / json.loads(pointer)['generation_id'] / 'risk.json'
    risk.unlink()
    with pytest.raises(SystemExit, match='недоступна'):
        _ensure_models(tmp_path, as_of + timedelta(days=1))
    assert not risk.exists()
    assert (tmp_path / 'active.json').read_bytes() == pointer
