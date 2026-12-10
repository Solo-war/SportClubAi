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
