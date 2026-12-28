import json
import os
import subprocess
import sys
from uuid import uuid4
from pathlib import Path

import httpx
import pytest


@pytest.fixture(scope="session", autouse=True)
def verify_audit_project():
    if os.environ.get("TEST_COMPOSE_PROJECT", "").startswith("sportclubai-audit-test-"):
        subprocess.run([sys.executable, "scripts/isolated_stack.py", "--verify"], check=True)


@pytest.fixture
def fixtures():
    return json.loads((Path(__file__).parents[1] / "demo" / "fixtures.json").read_text())


@pytest.fixture
def account():
    username = f"test-{uuid4().hex}"
    project = os.environ.get("TEST_COMPOSE_PROJECT", "sportclubai-questionnaire-test")
    subprocess.run([
        "docker", "compose", "-p", project, "exec", "-T",
        "-e", "DEMO_PASSWORD", "-e", f"DEMO_USERNAME={username}",
        "clients", "python", "-m", "backend.clients.seed",
    ], check=True, capture_output=True, text=True)
    return {"username": username, "password": os.environ["DEMO_PASSWORD"]}


@pytest.fixture
def signed_in(account):
    origin = os.environ.get("TEST_ORIGIN", "http://127.0.0.1:5186")
    with httpx.Client(base_url=origin, timeout=10) as client:
        response = client.post("/api/v1/auth/login", json=account)
        assert response.status_code == 200
        yield client
