import os
from uuid import UUID

import httpx
from fastapi import Request

from backend.common import ApiError, COOKIE, internal_headers
from backend.plan_contract import PlanContext


def clients_call(path, *, cookies=None):
    try:
        result = httpx.get(
            os.environ["CLIENTS_URL"] + path, headers=internal_headers(), cookies=cookies, timeout=3,
        )
        if cookies and result.status_code in (401, 403):
            code = "UNAUTHENTICATED" if result.status_code == 401 else "FORBIDDEN"
            raise ApiError(result.status_code, code, "Войдите в кабинет" if result.status_code == 401 else "Нет доступа")
        result.raise_for_status()
        return result.json()
    except (httpx.HTTPError, ValueError) as error:
        raise ApiError(503, "PROFILE_SERVICE_UNAVAILABLE", "Сервис клиентов временно недоступен") from error


def check_session(request: Request) -> UUID:
    token = request.cookies.get(COOKIE)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "Войдите в кабинет")
    try:
        result = clients_call("/internal/v1/auth/session", cookies={COOKIE: token})
        return UUID(result["client_id"])
    except (KeyError, TypeError, ValueError) as error:
        raise ApiError(503, "PROFILE_SERVICE_UNAVAILABLE", "Сервис клиентов временно недоступен") from error


def fetch_plan_context(client_id: UUID) -> PlanContext:
    try:
        context = PlanContext.model_validate(clients_call(f"/internal/v1/clients/{client_id}/plan-context"))
        if context.client_id != client_id:
            raise ValueError("Unexpected client ID in plan context")
        return context
    except ValueError as error:
        raise ApiError(503, "PROFILE_SERVICE_UNAVAILABLE", "Сервис клиентов временно недоступен") from error
