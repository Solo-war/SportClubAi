from uuid import uuid4

from sqlalchemy import event

from backend.engagement.models import DeliveryPreference
from backend.tests.test_engagement_retention_api import retention_api_client


def test_origin_is_scoped_and_unknown_does_not_inherit_model_label(retention_api_client, monkeypatch):
    from backend.engagement import staff_api

    client, _, as_actor = retention_api_client
    synthetic, unknown, foreign = uuid4(), uuid4(), uuid4()
    headers = as_actor(uuid4(), assigned_clients=[synthetic, unknown])
    monkeypatch.setattr(staff_api, 'staff_client_metadata', lambda request: (
        [synthetic, unknown], {synthetic: 'synthetic_v1', foreign: 'synthetic_v1'}, {}
    ), raising=False)
    monkeypatch.setattr(staff_api, 'predict_staff_batch', lambda ids, now: {})
    data = client.get('/api/v1/staff/engagement/clients', headers=headers).json()['items']
    rows = {row['client_id']: row for row in data}
    assert set(rows) == {str(synthetic), str(unknown)}
    assert rows[str(synthetic)]['data_origin'] == 'synthetic_v1'
    assert rows[str(unknown)].get('data_origin') is None


def test_delivery_channels_are_batched_and_preserve_defaults(retention_api_client, monkeypatch):
    from backend.engagement import staff_api

    client, factory, as_actor = retention_api_client
    ids = [uuid4() for _ in range(100)]
    with factory.begin() as db:
        db.add(DeliveryPreference(client_id=ids[0], inbox_enabled=False, email_enabled=True,
                                  email_address='demo@example.invalid'))
    monkeypatch.setattr(staff_api, 'staff_client_metadata', lambda request: (ids, {}, {}), raising=False)
    monkeypatch.setattr(staff_api, 'predict_staff_batch', lambda ids, now: {})
    statements = []
    engine = factory.kw['bind']

    def observe(conn, cursor, statement, params, context, many):
        if 'delivery_preferences' in statement.lower():
            statements.append(statement)

    event.listen(engine, 'before_cursor_execute', observe)
    try:
        response = client.get('/api/v1/staff/engagement/clients', headers=as_actor(uuid4(), assigned_clients=ids), params={'limit': 100})
    finally:
        event.remove(engine, 'before_cursor_execute', observe)
    assert response.status_code == 200
    rows = {row['client_id']: row for row in response.json()['items']}
    assert rows[str(ids[0])]['enabled_channels'] == ['email']
    assert rows[str(ids[1])]['enabled_channels'] == ['inbox']
    assert len(statements) == 1
