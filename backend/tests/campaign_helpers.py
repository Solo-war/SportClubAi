from uuid import UUID

import httpx

CLUB_OWNER = UUID('00000000-0000-0000-0000-000000000a01')


def install_club_scope(monkeypatch):
    """Represent active Clients service accounts for database-only campaign tests."""
    clients = set()
    monkeypatch.setenv('CLIENTS_URL', 'http://clients')
    monkeypatch.setenv('SERVICE_KEY', 'campaign-test-key')

    def post(url, *, json, **kwargs):
        items = []
        for actor in json['actors']:
            allowed = actor['actor_id'] == str(CLUB_OWNER) and actor['scope'] == 'club'
            items.append(actor | {'authorized': allowed, 'client_ids': list(map(str, clients)) if allowed else []})
        return httpx.Response(200, json={'items': items}, request=httpx.Request('POST', url))

    monkeypatch.setattr('backend.auth_client.httpx.post', post)
    return clients
