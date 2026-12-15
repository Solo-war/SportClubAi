from fastapi.testclient import TestClient

from backend.catalog.main import app


def test_fixture_candidates_return_version_and_evidence(monkeypatch, fixtures):
    monkeypatch.setenv("SERVICE_KEY", "catalog-test-key")
    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    catalog = fixtures["synthetic_catalog"]
    requested = [
        "urn:ai-trainer:fixture:exercise:lower-short",
        "urn:ai-trainer:fixture:exercise:lower-long",
        "urn:ai-trainer:fixture:exercise:replacement-compact",
    ]
    request = {
        "exercise_iris": requested + ["urn:unknown"],
        "limitation_iris": [],
        "context_version": "00000000-0000-0000-0000-000000000001",
    }
    path = "/internal/v1/catalog/evaluate-candidates"
    headers = {"X-Service-Key": "catalog-test-key"}
    with TestClient(app) as client:
        assert client.post(path, json=request).status_code == 403
        response = client.post(path, json=request, headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert data["catalog_version"] == catalog["catalog_version"]
        assert [row["estimated_position_minutes"] for row in data["candidates"]] == [22, 31, 19]
        assert all(row["evidence"]["state"] == "confirmed_for_scope" for row in data["candidates"])
        assert data["unknown_iris"] == ["urn:unknown"]

        monkeypatch.delenv("PLAN_CATALOG_SOURCE")
        failed = client.post(path, json=request, headers=headers)
        assert failed.status_code == 503
        assert failed.json()["error"]["code"] == "CATALOG_UNAVAILABLE"
