import httpx
import os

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
