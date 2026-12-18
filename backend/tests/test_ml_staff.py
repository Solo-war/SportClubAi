import json
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from backend.engagement.models import ActivitySummary, Campaign, RiskUpdate
from backend.tests.test_engagement_retention_api import retention_api_client


PATH = "/api/v1/staff/engagement/clients"
SAVED_AT = datetime(2026, 12, 12, 10, tzinfo=UTC)
FEATURES = {
    "visits_30d": 4, "days_since_visit": 3, "workouts_30d": 0,
    "mean_rpe_30d": None, "high_fatigue_fraction_30d": None,
}


def test_incompatible_model_feature_schema_is_not_served(models):
    from backend.ml.inference import load_active_model

    path = models / 'risk.json'
    data = json.loads(path.read_text())
    data.update(feature_names=['workouts_30d'], coef=[1], mean=[0], impute=[0], scale=[1])
    path.write_text(json.dumps(data))
    assert load_active_model(models, 'risk') is None


@pytest.fixture
def models(monkeypatch, tmp_path):
    monkeypatch.setenv("TRAINING_URL", "http://training.internal")
    monkeypatch.setenv("ML_MODEL_DIR", str(tmp_path))
    common = {
        "schema_version": 1, "data_source": "synthetic_v1", "trained_at": SAVED_AT.isoformat(),
        "feature_names": [*FEATURES, "mean_rpe_30d_missing", "high_fatigue_fraction_30d_missing"],
        "mean": [0] * 7, "impute": [0] * 7, "scale": [1] * 7,
    }
    for kind, params in [
        ("behavior", {"centers": [[0] * 7, [4, 3, 0, 0, 0, 1, 1], [10] * 7]}),
        ("risk", {"coef": [0] * 7, "intercept": 0}),
    ]:
        (tmp_path / f"{kind}.json").write_text(json.dumps({
            **common, **params, "kind": kind, "model_version": f"{kind}-test",
        }))
    return tmp_path


@pytest.fixture
def history(monkeypatch, models):
    requests = []
    items = {}

    def send(url, *, headers, json, timeout):
        assert url == "http://training.internal/internal/v1/ml/history-features"
        assert headers == {"X-Service-Key": "test-service-key"}
        assert timeout == 2
        requests.append(json)
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "as_of": json["as_of"],
            "items": [
                {"client_id": cid, **items.get(cid, {"status": "ready", "features": FEATURES})}
                for cid in reversed(json["client_ids"])
            ],
        })

    monkeypatch.setattr(httpx, "post", send)
    return requests, items


@pytest.mark.parametrize("count, batches", [(100, [100]), (101, [100, 1])])
def test_one_history_call_per_page_of_unique_assigned_clients(retention_api_client, history, count, batches):
    client, _, as_actor = retention_api_client
    requests, items = history
    ids = sorted(uuid4() for _ in range(count))
    items[str(ids[0])] = {"status": "insufficient_history", "features": None}
    assert client.get(PATH).status_code == 401
    assert client.get(PATH, headers=as_actor(uuid4(), role="client")).status_code == 403
    assert client.get(PATH, headers=as_actor(uuid4())).json() == {"items": [], "total": 0, "has_more": False}
    assert not requests

    headers = as_actor(uuid4(), assigned_clients=[*ids, ids[0]])
    rows = {}
    for offset in range(0, count, 100):
        response = client.get(PATH, params={"limit": 100, "offset": offset}, headers=headers)
        assert response.status_code == 200
        page = response.json()
        assert page["total"] == count and page["has_more"] == (offset + 100 < count)
        rows.update({row["client_id"]: row for row in page["items"]})
    assert [len(body["client_ids"]) for body in requests] == batches
    assert [cid for body in requests for cid in body["client_ids"]] == list(map(str, ids))
    snapshots = {cid: datetime.fromisoformat(body["as_of"]) for body in requests for cid in body["client_ids"]}
    assert all(as_of.tzinfo == UTC for as_of in snapshots.values())
    assert set(rows) == set(map(str, ids))
    for result in rows[str(ids[0])]["ml_prediction"].values():
        assert result["status"] == "insufficient_history"
        assert result["value"] is None
    for cid in ids[1:]:
        prediction = rows[str(cid)]["ml_prediction"]
        for key, value, version in (("cluster", 1, "behavior-test"), ("risk", 0.5, "risk-test")):
            result = prediction[key]
            assert result["status"] == "ready"
            assert result["value"] == value
            assert result["model_version"] == version
            assert result["data_source"] == "synthetic_v1"
            assert datetime.fromisoformat(result["as_of"]) == snapshots[str(cid)]
        assert rows[str(cid)]["risk_score"] is None


@pytest.mark.parametrize("failure", [None, "timeout", "error", "mismatched_time", "missing_client"])
def test_get_preserves_manual_and_bayesian_scores_and_campaign_state(
    retention_api_client, history, monkeypatch, caplog, failure,
):
    client, factory, as_actor = retention_api_client
    manual, bayes, foreign = uuid4(), uuid4(), uuid4()
    campaign_id = uuid4()
    with factory.begin() as db:
        for cid, source, score in [(manual, "manual", 0.25), (bayes, "return_visit_confirmed", 0.65),
                                   (foreign, "manual", 0.75)]:
            db.add(ActivitySummary(
                client_id=cid, last_visit_id=uuid4(), last_visited_at=SAVED_AT, next_check_at=SAVED_AT,
                absence_period_key="test", risk_source=source, risk_score=score, risk_updated_at=SAVED_AT,
                risk_model_version="saved-v1",
            ))
        db.add(Campaign(id=campaign_id, name="Test", status="paused", channels=["inbox"],
                        subject_template="Subject", body_template="Body", updated_at=SAVED_AT))

    if failure:
        def fail(url, *, json, **kwargs):
            if failure == "timeout":
                raise httpx.ReadTimeout(f"timeout for {manual}")
            if failure == "error":
                return httpx.Response(503, request=httpx.Request("POST", url), text=str(bayes))
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "as_of": SAVED_AT.isoformat() if failure == "mismatched_time" else json["as_of"],
                "items": [{"client_id": cid, "status": "ready", "features": FEATURES}
                          for cid in json["client_ids"]] if failure == "mismatched_time" else [],
            })
        monkeypatch.setattr(httpx, "post", fail)

    response = client.get(PATH, headers=as_actor(uuid4(), assigned_clients=[manual, bayes]))
    assert response.status_code == 200
    rows = {row["client_id"]: row for row in response.json()["items"]}
    assert set(rows) == {str(manual), str(bayes)}
    with factory() as db:
        for cid, source, score in [(manual, "manual", 0.25), (bayes, "return_visit_confirmed", 0.65)]:
            row = rows[str(cid)]
            summary = db.get(ActivitySummary, cid)
            assert row["risk_score"] == summary.risk_score == score
            assert row["risk_source"] == summary.risk_source == source
            assert row["risk_model_version"] == summary.risk_model_version == "saved-v1"
            assert datetime.fromisoformat(row["risk_updated_at"]) == SAVED_AT
            assert summary.risk_updated_at.replace(tzinfo=UTC) == SAVED_AT
            for result in row["ml_prediction"].values():
                assert result["status"] == ("history_unavailable" if failure else "ready")
                if failure:
                    assert result["value"] is None
        assert db.scalars(select(RiskUpdate)).all() == []
        campaign = db.get(Campaign, campaign_id)
        assert campaign.status == "paused"
        assert campaign.updated_at.replace(tzinfo=UTC) == SAVED_AT
    if failure:
        assert "history_unavailable" in caplog.text
        assert all(str(cid) not in caplog.text for cid in (manual, bayes, foreign))


@pytest.mark.parametrize("kind, key, other", [("behavior", "cluster", "risk"), ("risk", "risk", "cluster")])
def test_missing_model_leaves_other_prediction_ready(retention_api_client, history, models, kind, key, other):
    client, _, as_actor = retention_api_client
    (models / f"{kind}.json").unlink()
    row = client.get(PATH, headers=as_actor(uuid4(), assigned_clients=[uuid4()])).json()["items"][0]
    prediction = row["ml_prediction"]
    assert prediction[key]["status"] == "model_unavailable"
    assert prediction[key]["value"] is None
    assert prediction[key]["model_version"] is None
    assert prediction[other]["status"] == "ready"
    assert prediction[other]["value"] is not None


def test_invalid_risk_inference_preserves_cluster_and_logs_only_failure_metadata(
    retention_api_client, history, monkeypatch, caplog,
):
    client, _, as_actor = retention_api_client
    cid = uuid4()
    monkeypatch.setattr("backend.engagement.ml_predictions.predict_risk", lambda *_: float("nan"))
    row = client.get(PATH, headers=as_actor(uuid4(), assigned_clients=[cid])).json()["items"][0]
    prediction = row["ml_prediction"]
    assert prediction["risk"]["status"] == "model_unavailable"
    assert prediction["risk"]["value"] is None
    assert prediction["cluster"]["status"] == "ready"
    assert "risk-test" in caplog.text
    assert str(cid) not in caplog.text


def test_history_batch_only_for_page(retention_api_client, history):
    from sqlalchemy import event

    client, factory, as_actor = retention_api_client
    requests, _ = history
    ids = sorted(uuid4() for _ in range(1000))
    headers = as_actor(uuid4(), assigned_clients=list(reversed(ids)))
    preference_calls = []
    engine = factory.kw['bind']
    def observe(conn, cursor, statement, params, context, many):
        if 'FROM delivery_preferences' in statement:
            preference_calls.append(params)
    event.listen(engine, 'before_cursor_execute', observe)
    try:
        response = client.get(PATH, params={'limit': 50, 'offset': 100}, headers=headers)
    finally:
        event.remove(engine, 'before_cursor_execute', observe)
    assert len(preference_calls) == 1 and len(preference_calls[0]) == 50
    assert response.status_code == 200
    result = response.json()
    assert result['total'] == 1000 and result['has_more'] is True
    assert [row['client_id'] for row in result['items']] == list(map(str, ids[100:150]))
    assert len(requests) == 1 and requests[0]['client_ids'] == list(map(str, ids[100:150]))
    assert client.get(PATH, params={'offset': 1000}, headers=headers).json() == {
        'items': [], 'total': 1000, 'has_more': False,
    }
    assert len(requests) == 1


def test_single_model_corruption_preserves_other_prediction(retention_api_client, history, models):
    from backend.ml.inference import load_active_model
    from backend.ml.train import train_models

    client, _, as_actor = retention_api_client
    train_models(models, seed=42, as_of=SAVED_AT, n_clients=100)
    headers = as_actor(uuid4(), assigned_clients=[uuid4()])
    prediction = client.get(PATH, headers=headers).json()['items'][0]['ml_prediction']
    assert prediction['risk']['status'] == prediction['cluster']['status'] == 'ready'
    assert datetime.fromisoformat(prediction['risk']['data_as_of']) == SAVED_AT
    pointer = json.loads((models / 'active.json').read_text())
    risk = models / 'generations' / pointer['generation_id'] / 'risk.json'
    risk.write_text('{}')

    prediction = client.get(PATH, headers=headers).json()['items'][0]['ml_prediction']
    assert prediction['risk']['status'] == 'model_unavailable'
    assert prediction['risk']['value'] is None
    assert prediction['cluster']['status'] == 'ready'
    assert load_active_model(models, 'replacement') is not None
