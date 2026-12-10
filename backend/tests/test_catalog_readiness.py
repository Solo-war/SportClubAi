from fastapi.testclient import TestClient

from backend.catalog.main import app


def test_synthetic_catalog_readiness_does_not_require_owl(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAN_CATALOG_SOURCE", "synthetic")
    monkeypatch.setenv("OWL_PATH", str(tmp_path / "missing.owl"))
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 200


def test_real_catalog_readiness_fails_for_invalid_ontology(monkeypatch, tmp_path):
    monkeypatch.delenv("PLAN_CATALOG_SOURCE", raising=False)
    monkeypatch.setenv("OWL_PATH", str(tmp_path / "missing.owl"))
    with TestClient(app) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["reason"] == "ONTOLOGY_UNAVAILABLE"
