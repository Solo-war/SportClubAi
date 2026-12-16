import json
import os
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import pytest


ROOT = Path(__file__).resolve().parents[2]


def test_existing_legacy_replacement_model_is_preserved(tmp_path):
    from datetime import UTC, datetime
    from backend.ml.train import train_models
    from backend.demo.init_demo import _ensure_models

    as_of = datetime(2026, 12, 15, tzinfo=UTC)
    train_models(tmp_path, seed=42, as_of=as_of, n_clients=100)
    path = tmp_path / 'replacement.json'
    model = json.loads(path.read_text())
    model['schema_version'] = 1
    model['model_version'] = 'replacement-synthetic-v1'
    for key in ('feature_names', 'impute', 'mean', 'scale', 'coef'):
        model[key] = model[key][:-1]
    path.write_text(json.dumps(model))
    before = path.read_bytes()
    _ensure_models(tmp_path, as_of)
    assert path.read_bytes() == before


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
