import os
import httpx

from backend.common import ApiError, internal_headers


def references():
    try:
        response = httpx.get(
            os.environ["CATALOG_URL"] + "/internal/v1/catalog/form-references",
            headers=internal_headers(), timeout=3,
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise ApiError(503, "CATALOG_UNAVAILABLE", "Справочник временно недоступен") from error
