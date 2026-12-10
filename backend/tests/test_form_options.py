import httpx


def test_form_options_s18(signed_in, fixtures):
    path = "/api/v1/plans/form-options"
    with httpx.Client(base_url=signed_in.base_url) as anonymous:
        assert anonymous.get(path).status_code == 401
    result = signed_in.get(path)
    assert result.status_code == 200
    data = result.json()
    expected = next(case["expected"] for case in fixtures["scenarios"] if case["id"] == "S18")
    assert data["supported_goal_frequency_pairs"] == expected["supported_goal_frequency_pairs"]
    assert expected["reference_contains_limitation_iri"] in {item["id"] for item in data["limitations"]}


def test_catalog_unavailable():
    from unittest.mock import patch

    from fastapi.testclient import TestClient
    from backend.training.main import app

    request = httpx.Request("GET", "http://catalog/internal/v1/catalog/form-references")
    with (
        patch("backend.training.main.check_session"),
        patch.dict("os.environ", {"CATALOG_URL": "http://catalog", "SERVICE_KEY": "test-key"}),
        patch("backend.catalog.client.httpx.get", side_effect=httpx.ConnectError("unavailable", request=request)),
        TestClient(app) as client,
    ):
        result = client.get("/api/v1/plans/form-options")
    assert result.status_code == 503
    assert result.json()["error"]["code"] == "CATALOG_UNAVAILABLE"
