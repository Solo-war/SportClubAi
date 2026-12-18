from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.common import COOKIE


@pytest.fixture
def accounts(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite://')
    monkeypatch.setenv('SERVICE_KEY', 'accounts-test-key')
    monkeypatch.setenv('COOKIE_SECURE', 'false')
    from backend.clients.auth import Client, LoginSession, StaffClientAccess, token_hash
    from backend.clients.db import database
    from backend.clients.main import app

    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Client.metadata.create_all(engine, tables=[Client.__table__, LoginSession.__table__, StaffClientAccess.__table__])
    factory = sessionmaker(engine, expire_on_commit=False)

    def test_database():
        with factory() as db:
            yield db

    def create(role):
        token = uuid4().hex
        with factory.begin() as db:
            actor = Client(username=token, password_hash='unused', role=role)
            db.add(actor)
            db.flush()
            db.add(LoginSession(client_id=actor.id, token_hash=token_hash(token),
                                expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        return actor.id, {"cookie": f"{COOKIE}={token}"}

    app.dependency_overrides[database] = test_database
    try:
        with TestClient(app) as web:
            yield web, create, factory
    finally:
        app.dependency_overrides.pop(database)
        engine.dispose()


def test_logout_revokes_token(accounts):
    web, create, _ = accounts
    _, headers = create('client')
    assert web.get('/api/v1/auth/session', headers=headers).status_code == 200
    response = web.post('/api/v1/auth/logout', headers=headers)
    assert response.status_code == 200
    assert response.json() == {'ok': True}
    assert 'Max-Age=0' in response.headers['set-cookie']
    assert web.get('/api/v1/auth/session', headers=headers).status_code == 401
    assert web.post('/api/v1/auth/logout', headers=headers).status_code == 200


def test_admin_account_assignment(accounts):
    web, create, factory = accounts
    _, client_headers = create('client')
    staff_id, staff_headers = create('staff')
    admin_id, admin_headers = create('admin')
    path = '/api/v1/admin/accounts'
    data = {'username': 'new-client', 'password': 'test-password', 'role': 'client'}
    for headers in (client_headers, staff_headers):
        assert web.get(path, headers=headers).status_code == 403
        assert web.post(path, headers=headers, json=data).status_code == 403
    response = web.post(path, headers=admin_headers, json=data)
    assert response.status_code == 201
    account = response.json()
    client_id = account['id']
    assert account['role'] == 'client'
    assert 'password_hash' not in account
    assert web.post(path, headers=admin_headers, json=data).status_code == 409
    assert web.post(path, headers=admin_headers, json=data | {'username': 'new-admin', 'role': 'admin'}).status_code == 422
    assignment = f'/api/v1/admin/staff/{staff_id}/clients/{client_id}'
    assert web.put(assignment, headers=staff_headers).status_code == 403
    assert web.put(assignment, headers=admin_headers).status_code == 200
    assert web.put(assignment, headers=admin_headers).status_code == 200
    auth = {'X-Service-Key': 'accounts-test-key'}
    assert web.get('/internal/v1/auth/staff/clients', headers=staff_headers | auth).json()['client_ids'] == [client_id]
    login = '/api/v1/auth/login'
    credentials = {'username': data['username'], 'password': data['password']}
    token = web.post(login, json=credentials).cookies.get(COOKIE)
    token2 = web.post(login, json=credentials).cookies.get(COOKIE)
    assert token and token2 and token != token2
    detail = f'{path}/{client_id}'
    assert web.patch(detail, headers=admin_headers, json={'disabled': True}).status_code == 200
    for token_value in (token, token2):
        assert web.get('/api/v1/auth/session', headers={'cookie': f'{COOKIE}={token_value}'}).status_code == 401
    assert web.post(login, json=credentials).status_code == 401
    assert web.get('/internal/v1/auth/staff/clients', headers=staff_headers | auth).json()['client_ids'] == []
    assert web.patch(detail, headers=admin_headers, json={'disabled': False}).status_code == 200
    token = web.post(login, json=credentials).cookies.get(COOKIE)
    assert token
    assert web.patch(detail, headers=admin_headers, json={'password': 'new-password'}).status_code == 200
    assert web.get('/api/v1/auth/session', headers={'cookie': f'{COOKIE}={token}'}).status_code == 401
    assert web.post(login, json=credentials).status_code == 401
    assert web.post(login, json=credentials | {'password': 'new-password'}).status_code == 200
    assert web.patch(detail, headers=admin_headers, json={'role': 'staff'}).status_code == 422
    assert web.patch(f'{path}/{admin_id}', headers=admin_headers, json={'disabled': True}).status_code == 403
    assert web.delete(assignment, headers=admin_headers).status_code == 200
    assert web.delete(assignment, headers=admin_headers).status_code == 200
    assert web.get('/internal/v1/auth/staff/clients', headers=staff_headers | auth).json()['client_ids'] == []
    from backend.clients.auth import Client
    with factory() as db:
        assert db.scalar(select(Client).where(Client.username == data['username'])) is not None


def test_campaign_scopes_current_membership(accounts):
    web, create, _ = accounts
    staff_id, _ = create('staff')
    admin_id, admin_headers = create('admin')
    client_a, _ = create('client')
    client_b, _ = create('client')
    assignment = f'/api/v1/admin/staff/{staff_id}/clients/{client_a}'
    assert web.put(assignment, headers=admin_headers).status_code == 200
    actors = [{'actor_id': str(actor), 'scope': scope} for actor, scope in (
        (staff_id, 'assigned'), (staff_id, 'club'), (admin_id, 'club'), (admin_id, 'assigned'), (client_a, 'assigned')
    )]
    path = '/internal/v1/auth/campaign-scopes'
    headers = {'X-Service-Key': 'accounts-test-key'}

    def scopes():
        response = web.post(path, headers=headers, json={'actors': actors})
        assert response.status_code == 200
        return response.json()['items']

    assert web.post(path, json={'actors': actors}).status_code == 403
    items = scopes()
    assert [item['authorized'] for item in items] == [True, False, True, False, False]
    assert items[0]['client_ids'] == [str(client_a)]
    assert set(items[2]['client_ids']) == {str(client_a), str(client_b)}
    assert web.delete(assignment, headers=admin_headers).status_code == 200
    assert scopes()[0]['client_ids'] == []
    assert web.patch(f'/api/v1/admin/accounts/{staff_id}', headers=admin_headers, json={'disabled': True}).status_code == 200
    assert scopes()[0]['authorized'] is False
    assert web.patch(f'/api/v1/admin/accounts/{client_b}', headers=admin_headers, json={'disabled': True}).status_code == 200
    assert scopes()[2]['client_ids'] == [str(client_a)]
    assert web.post(path, headers=headers, json={'actors': actors * 21}).status_code == 422
    assert web.post(path, headers=headers, json={'actors': [{'actor_id': str(staff_id), 'scope': 'unknown'}]}).status_code == 422


def test_admin_bootstrap_is_idempotent(accounts, monkeypatch):
    _, create, factory = accounts
    from backend.clients.auth import Client
    from backend.clients import admin_api
    monkeypatch.setattr(admin_api, 'SessionFactory', factory)
    monkeypatch.setenv('ADMIN_USERNAME', 'administrator')
    monkeypatch.setenv('ADMIN_PASSWORD', 'first-password')
    admin_api.main()
    with factory() as db:
        account = db.scalar(select(Client).where(Client.username == 'administrator'))
        original = (account.id, account.password_hash, account.role)
    monkeypatch.setenv('ADMIN_PASSWORD', 'second-password')
    admin_api.main()
    with factory() as db:
        account = db.scalar(select(Client).where(Client.username == 'administrator'))
        assert (account.id, account.password_hash, account.role) == original
        assert account.role == 'admin'
    staff_id, _ = create('staff')
    with factory() as db:
        username = db.get(Client, staff_id).username
    monkeypatch.setenv('ADMIN_USERNAME', username)
    with pytest.raises(SystemExit):
        admin_api.main()
    with factory() as db:
        assert db.get(Client, staff_id).role == 'staff'
