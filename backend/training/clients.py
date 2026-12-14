from uuid import UUID

import httpx  # Keep re-exported module reference for tests patching training.clients.httpx.get.

from backend.auth_client import (
    StaffIdentity,
    _check_role_session,
    _session_cookies,
    check_session,
    check_staff_session,
    clients_call,
    require_staff_client,
    staff_client_ids,
)
from backend.common import ApiError
from backend.plan_contract import PlanContext


def fetch_plan_context(client_id: UUID) -> PlanContext:
    try:
        context = PlanContext.model_validate(clients_call(f"/internal/v1/clients/{client_id}/plan-context"))
        if context.client_id != client_id:
            raise ValueError("Unexpected client ID in plan context")
        return context
    except ValueError as error:
        raise ApiError(503, "PROFILE_SERVICE_UNAVAILABLE", "Сервис клиентов временно недоступен") from error
