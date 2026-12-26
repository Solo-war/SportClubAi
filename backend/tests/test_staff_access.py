from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.common import ApiError, COOKIE, application
from backend.training import clients as training_clients


INTERNAL_SESSION = "/internal/v1/auth/session"
STAFF_CLIENTS = "/internal/v1/auth/staff/clients"
SERVICE_HEADERS = {"X-Service-Key": "staff-access-test"}


@pytest.fixture
def auth(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("SERVICE_KEY", SERVICE_HEADERS["X-Service-Key"])
    monkeypatch.setenv("CLIENTS_URL", "http://clients")
    from backend.clients.auth import Client, LoginSession, StaffClientAccess, router, token_hash
    from backend.clients.db import database

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    auth_app = application()
    auth_app.include_router(router)

    def test_database():
        with Session(engine) as db:
            yield db

    auth_app.dependency_overrides[database] = test_database
    Client.metadata.create_all(
        engine, tables=[Client.__table__, LoginSession.__table__, StaffClientAccess.__table__],
    )

    def account(role):
        account_id = uuid4()
        token = uuid4().hex
        with Session(engine) as db:
            db.add(Client(id=account_id, username=token, password_hash="unused", role=role))
            db.flush()
            db.add(LoginSession(
                client_id=account_id,
                token_hash=token_hash(token),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            ))
            db.commit()
        return account_id, token

    def assign(staff_id, client_id):
        with Session(engine) as db:
            db.add(StaffClientAccess(staff_id=staff_id, client_id=client_id))
            db.commit()

    with TestClient(auth_app, base_url="http://clients") as web:
        def dispatch(url, *, headers, cookies, timeout):
            return web.get(url, headers=headers | cookie_header(cookies[COOKIE]))

        monkeypatch.setattr(training_clients.httpx, "get", dispatch)
        yield web, account, assign
    engine.dispose()


def cookie_header(token):
    return {"cookie": f"{COOKIE}={token}"}


def session_request(token):
    cookie = cookie_header(token)["cookie"].encode()
    return Request({"type": "http", "headers": [(b"cookie", cookie)]})


@pytest.mark.parametrize("path", [INTERNAL_SESSION, STAFF_CLIENTS])
def test_internal_auth_requires_session(auth, path):
    web, _, _ = auth
    response = web.get(path, headers=SERVICE_HEADERS)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_staff_client_list_requires_service_key(auth):
    web, account, _ = auth
    _, staff_token = account("staff")
    response = web.get(STAFF_CLIENTS, headers=cookie_header(staff_token))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_client_cannot_access_internal_staff_list(auth):
    web, account, _ = auth
    _, client_token = account("client")
    response = web.get(STAFF_CLIENTS, headers=SERVICE_HEADERS | cookie_header(client_token))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_staff_session_exposes_actual_role(auth):
    web, account, _ = auth
    staff_id, staff_token = account("staff")
    headers = cookie_header(staff_token)
    assert web.get("/api/v1/auth/session", headers=headers).json() == {"role": "staff"}
    assert web.get(INTERNAL_SESSION, headers=headers | SERVICE_HEADERS).json() == {
        "client_id": str(staff_id), "role": "staff",
    }


def test_client_transport_rejects_staff_session(auth):
    _, account, _ = auth
    _, staff_token = account("staff")
    with pytest.raises(ApiError) as error:
        training_clients.check_session(session_request(staff_token))
    assert error.value.status == 403
    assert error.value.payload["error"]["code"] == "FORBIDDEN"


def test_staff_transport_returns_account_identity(auth):
    _, account, _ = auth
    staff_id, staff_token = account("staff")
    assert training_clients.check_staff_session(session_request(staff_token)).actor_id == staff_id


def test_staff_transport_rejects_client_session(auth):
    _, account, _ = auth
    _, client_token = account("client")
    with pytest.raises(ApiError) as error:
        training_clients.check_staff_session(session_request(client_token))
    assert error.value.status == 403
    assert error.value.payload["error"]["code"] == "FORBIDDEN"


def test_staff_transport_hides_clients_outside_assignments(auth):
    _, account, _ = auth
    _, staff_token = account("staff")
    client_id, _ = account("client")
    with pytest.raises(ApiError) as error:
        training_clients.require_staff_client(session_request(staff_token), client_id)
    assert error.value.status == 404
    assert error.value.payload["error"]["code"] == "NOT_FOUND"


def test_staff_transport_lists_only_clients_assigned_to_current_staff_member(auth):
    _, account, assign = auth
    staff_id, staff_token = account("staff")
    other_staff_id, _ = account("staff")
    assigned_id, _ = account("client")
    other_client_id, _ = account("client")
    request = session_request(staff_token)

    assert training_clients.staff_client_ids(request) == []
    assign(staff_id, assigned_id)
    assign(other_staff_id, other_client_id)
    assign(staff_id, other_staff_id)

    assert training_clients.staff_client_ids(request) == [assigned_id]
    assert training_clients.require_staff_client(request, assigned_id) is None


def test_internal_staff_origin_metadata_is_limited_to_assigned_clients(auth):
    from backend.clients.auth import Client
    from backend.clients.db import database

    web, account, assign = auth
    staff_id, token = account('staff')
    assigned_id, _ = account('client')
    foreign_id, _ = account('client')
    assign(staff_id, assigned_id)
    connection = web.app.dependency_overrides[database]()
    db = next(connection)
    db.get(Client, assigned_id).data_origin = 'synthetic_v1'
    db.get(Client, assigned_id).username = 'assigned-client'
    db.get(Client, foreign_id).data_origin = 'synthetic_v1'
    db.get(Client, foreign_id).username = 'foreign-client'
    db.commit()
    connection.close()
    response = web.get(STAFF_CLIENTS, headers=SERVICE_HEADERS | cookie_header(token))
    assert response.status_code == 200
    assert response.json()['client_ids'] == [str(assigned_id)]
    assert response.json()['client_origins'] == {str(assigned_id): 'synthetic_v1'}
    assert response.json()['client_labels'] == {str(assigned_id): 'assigned-client'}


def test_staff_transport_reports_unavailable_profile_service(auth, monkeypatch):
    _, account, _ = auth
    _, staff_token = account("staff")

    def unavailable(*args, **kwargs):
        raise httpx.ConnectError("Service is unavailable")

    monkeypatch.setattr(training_clients.httpx, "get", unavailable)
    with pytest.raises(ApiError) as error:
        training_clients.staff_client_ids(session_request(staff_token))
    assert error.value.status == 503
    assert error.value.payload["error"]["code"] == "PROFILE_SERVICE_UNAVAILABLE"


@pytest.mark.parametrize("session_data", [
    {"client_id": 42, "role": "staff"},
    {"client_id": "d760b74f-6ccc-4e51-808d-a2cb3e43133e", "role": None},
])
def test_staff_transport_reports_invalid_profile_service_response(auth, monkeypatch, session_data):
    _, account, _ = auth
    _, staff_token = account("staff")

    def malformed(url, **kwargs):
        return httpx.Response(200, json=session_data, request=httpx.Request("GET", url))

    monkeypatch.setattr(training_clients.httpx, "get", malformed)
    with pytest.raises(ApiError) as error:
        training_clients.check_staff_session(session_request(staff_token))
    assert error.value.status == 503
    assert error.value.payload["error"]["code"] == "PROFILE_SERVICE_UNAVAILABLE"
