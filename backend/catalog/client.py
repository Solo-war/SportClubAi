import os
from uuid import UUID
import httpx

from backend.common import ApiError, internal_headers
from backend.plan_contract import CatalogEvaluation, EvaluateCandidatesRequest


def references():
    try:
        response = httpx.get(
            os.environ["CATALOG_URL"] + "/internal/v1/catalog/form-references",
            headers=internal_headers(), timeout=3,
        )
        response.raise_for_status()
        result = response.json()
        _check_origin(result.get("dataset_origin"))
        return result
    except (httpx.HTTPError, ValueError) as error:
        raise ApiError(503, "CATALOG_UNAVAILABLE", "Справочник временно недоступен") from error


def evaluate_candidates(exercise_iris: list[str], limitation_iris: list[str], context_version: UUID) -> CatalogEvaluation:
    request = EvaluateCandidatesRequest(
        exercise_iris=exercise_iris, limitation_iris=limitation_iris, context_version=context_version,
    )
    try:
        response = httpx.post(
            os.environ["CATALOG_URL"] + "/internal/v1/catalog/evaluate-candidates",
            headers=internal_headers(), json=request.model_dump(mode="json"), timeout=3,
        )
        response.raise_for_status()
        result = CatalogEvaluation.model_validate(response.json())
        _check_origin(result.dataset_origin)
        returned = [candidate.exercise_iri for candidate in result.candidates] + result.unknown_iris
        if len(returned) != len(set(returned)) or set(returned) != set(exercise_iris):
            raise ValueError("Catalog response does not correspond to requested IRIs")
        return result
    except (httpx.HTTPError, ValueError) as error:
        raise ApiError(503, "CATALOG_UNAVAILABLE", "Каталог временно недоступен") from error


def _check_origin(origin):
    expected = "educational_fixture" if os.environ.get("OWL_EDUCATIONAL_PROFILE") == "1" else None
    if origin != expected:
        raise ValueError("Catalog dataset origin does not match training profile")
