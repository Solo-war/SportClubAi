import json
import os
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def fixtures():
    return json.loads((Path(__file__).parents[1] / "demo" / "fixtures.json").read_text())


@pytest.fixture
def signed_in():
    origin = os.environ.get("TEST_ORIGIN", "http://127.0.0.1:5186")
    with httpx.Client(base_url=origin, timeout=10) as client:
        response = client.post("/api/v1/auth/login", json={
            "username": "demo", "password": os.environ["DEMO_PASSWORD"],
        })
        assert response.status_code == 200
        yield client
