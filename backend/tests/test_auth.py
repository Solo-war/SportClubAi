import httpx
import os

import pytest

BASE = os.environ.get("TEST_ORIGIN", "http://127.0.0.1:5186")


def test_client_session(account):
    with httpx.Client(base_url=BASE) as client:
        assert client.get("/api/v1/auth/session").status_code == 401
        path = "/api/v1/auth/login"
        assert client.post(path, json=account | {"password": "wrong"}).status_code == 401
        credentials = account
        assert client.post(path, json=credentials, headers={"Origin": "https://other.invalid"}).status_code == 403
        response = client.post(path, json=credentials)
        assert response.status_code == 200
        assert "httponly" in response.headers["set-cookie"].lower()
        assert client.get("/api/v1/auth/session").json() == {"role": "client"}


@pytest.mark.skipif(os.environ.get("RUN_LOGIN_RATE_LIMIT_TEST") != "1",
                    reason="Requires a dedicated gateway with a fresh rate limit zone")
def test_login_rate_limit(account):
    path = '/api/v1/auth/login'
    with httpx.Client(base_url=BASE, timeout=10) as client:
        assert client.post(path, json=account).status_code == 200
        statuses = [client.post(path, json={}).status_code for _ in range(90)]
        assert 429 in statuses
