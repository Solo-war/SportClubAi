import os

import httpx
from fastapi import Request

from backend.catalog.client import references
from backend.catalog.main import demo_data
from backend.common import ApiError, COOKIE, application, internal_headers

app = application()


def check_session(request):
    token = request.cookies.get(COOKIE)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "Войдите в кабинет")
    try:
        result = httpx.get(os.environ["CLIENTS_URL"] + "/internal/v1/auth/session",
                           headers=internal_headers(), cookies={COOKIE: token}, timeout=3)
        if result.status_code == 401:
            raise ApiError(401, "UNAUTHENTICATED", "Войдите в кабинет")
        if result.status_code == 403:
            raise ApiError(403, "FORBIDDEN", "Нет доступа")
        result.raise_for_status()
    except httpx.HTTPError as error:
        raise ApiError(503, "PROFILE_SERVICE_UNAVAILABLE", "Сервис клиентов временно недоступен") from error


@app.get("/api/v1/plans/form-options")
def form_options(request: Request):
    check_session(request)
    catalog = references()
    templates = demo_data()["templates"]
    pairs = sorted({(row["goal_code"], row["sessions_per_week"]) for row in templates["entries"]})
    return {
        "form_options_version": f"{templates['template_version']}:{catalog['catalog_version']}",
        "supported_goal_frequency_pairs": [
            {"goal_code": goal, "sessions_per_week": frequency} for goal, frequency in pairs
        ],
        "equipment": catalog["equipment"],
        "limitations": catalog["limitations"],
    }
