from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import os
import pytest

CONSENT = '/api/v1/clients/me/activity-import/consent'
IMPORT = '/api/v1/workouts/imported-activity'


def record(**changes):
    now = datetime.now(timezone.utc)
    return {
        'source': 'health_connect', 'record_type': 'steps', 'source_record_id': str(uuid4()),
        'source_package': 'com.example.synthetic', 'start_at': (now - timedelta(hours=2)).isoformat(),
        'end_at': (now - timedelta(hours=1)).isoformat(), 'source_modified_at': (now - timedelta(minutes=30)).isoformat(),
        'steps': 321, **changes,
    }


def grant(client):
    response = client.post(CONSENT)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['active']
    return result


def send(client, consent, rows):
    return client.post(IMPORT, json={'consent_version': consent, 'records': rows})


def test_health_consent_required_and_revoked(signed_in):
    assert signed_in.get(CONSENT).json()['active'] is False
    assert send(signed_in, str(uuid4()), [record()]).status_code == 403
    consent = grant(signed_in)['consent_version']
    assert grant(signed_in)['consent_version'] == consent
    assert signed_in.delete(CONSENT).json()['active'] is False
    assert send(signed_in, consent, [record()]).status_code == 403
    renewed = grant(signed_in)['consent_version']
    assert renewed != consent
    assert send(signed_in, consent, [record()]).status_code == 409


def test_health_import_idempotent_and_account_isolation(signed_in, account):
    consent = grant(signed_in)['consent_version']
    row = record()
    assert send(signed_in, consent, [row]).json() == {'inserted': 1, 'updated': 0, 'unchanged': 0}
    assert send(signed_in, consent, [row]).json() == {'inserted': 0, 'updated': 0, 'unchanged': 1}
    assert send(signed_in, consent, [row | {'steps': 654}]).status_code == 409
    later = row | {'steps': 456, 'source_modified_at': datetime.now(timezone.utc).isoformat()}
    assert send(signed_in, consent, [later]).json()['updated'] == 1
    assert send(signed_in, consent, [row]).json()['unchanged'] == 1
    assert signed_in.get(IMPORT).json()['items'][0]['steps'] == 456
    # A distinct account cannot import using the first account's consent or list its records.
    from subprocess import run
    username = 'activity-' + uuid4().hex
    run(['docker', 'compose', '-p', os.environ['TEST_COMPOSE_PROJECT'], 'exec', '-T', '-e', 'DEMO_PASSWORD', '-e', f'DEMO_USERNAME={username}', 'clients', 'python', '-m', 'backend.clients.seed'], check=True, capture_output=True)
    with httpx.Client(base_url=os.environ['TEST_ORIGIN']) as other:
        assert other.post('/api/v1/auth/login', json={'username': username, 'password': account['password']}).status_code == 200
        other_version = grant(other)['consent_version']
        assert send(other, consent, [row]).status_code == 409
        assert other.get(IMPORT).json()['items'] == []
        assert send(other, other_version, [row]).status_code == 200
        assert other.delete(IMPORT).json()['deleted'] == 1
    assert len(signed_in.get(IMPORT).json()['items']) == 1


@pytest.mark.parametrize('changes', [
    {'medical_clearance': True}, {'steps': -1}, {'steps': '100'}, {'exercise_type': 4},
    {'end_at': '2099-01-01T00:00:00Z'}, {'start_at': '2000-01-01T00:00:00Z'},
])
def test_health_import_rejects_clearance_fields_and_future_data(signed_in, changes):
    assert send(signed_in, grant(signed_in)['consent_version'], [record(**changes)]).status_code == 422
    assert signed_in.get(IMPORT).json()['items'] == []


def test_health_delete_only_imported_records(signed_in):
    consent = grant(signed_in)['consent_version']
    assert send(signed_in, consent, [record()]).status_code == 200
    assert signed_in.delete(CONSENT).status_code == 200
    assert signed_in.get(IMPORT).json()['items']
    assert signed_in.delete(IMPORT).json()['deleted'] == 1
    assert signed_in.get(IMPORT).json()['items'] == []


def test_health_import_never_creates_confirmed_visit_or_activity_summary(signed_in):
    from subprocess import check_output
    consent = grant(signed_in)
    cid = str(consent['client_id'])
    def counts():
        def count(database, table):
            return int(check_output(['docker', 'compose', '-p', os.environ['TEST_COMPOSE_PROJECT'], 'exec', '-T',
                'db', 'psql', '-U', 'clients', '-d', database, '-Atc', f"SELECT count(*) FROM {table} WHERE client_id = '{cid}'"], text=True))
        return [count('training_db', 'visits'), count('training_db', 'workout_sessions'), count('engagement_db', 'activity_summaries')]
    before = counts()
    assert send(signed_in, consent['consent_version'], [record(), record(record_type='exercise_session', exercise_type=56, steps=None)]).status_code == 200
    assert counts() == before
    assert signed_in.delete(IMPORT).json()['deleted'] == 2
    assert counts() == before


def test_health_unavailable_clients_prevents_import(signed_in):
    from subprocess import run
    consent = grant(signed_in)['consent_version']
    command = ['docker', 'compose', '-p', os.environ['TEST_COMPOSE_PROJECT']]
    try:
        run([*command, 'stop', 'clients'], check=True, capture_output=True)
        assert send(signed_in, consent, [record()]).status_code == 503
    finally:
        run([*command, 'up', '-d', '--wait', 'clients'], check=True, capture_output=True)
    assert signed_in.get(IMPORT).json()['items'] == []
