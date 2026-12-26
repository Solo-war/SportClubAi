import os
from dataclasses import dataclass
from uuid import UUID

import httpx
from fastapi import Request

from backend.common import ApiError, COOKIE, internal_headers


@dataclass(frozen=True)
class StaffIdentity:
    actor_id: UUID


def clients_call(path: str, *, cookies: dict[str, str] | None = None) -> dict:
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


def _session_cookies(request: Request) -> dict[str, str]:
    token = request.cookies.get(COOKIE)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "Войдите в кабинет")
    return {COOKIE: token}


def _session_identity(request: Request) -> tuple[UUID, str]:
    result = clients_call("/internal/v1/auth/session", cookies=_session_cookies(request))
    try:
        account_id = UUID(result["client_id"])
        actual_role = result["role"]
        if not isinstance(actual_role, str):
            raise TypeError("Expected an account role")
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ApiError(503, "PROFILE_SERVICE_UNAVAILABLE", "Сервис клиентов временно недоступен") from error
    return account_id, actual_role


def _check_role_session(request: Request, role: str) -> UUID:
    account_id, actual_role = _session_identity(request)
    if actual_role != role:
        raise ApiError(403, "FORBIDDEN", "Нет доступа")
    return account_id


def check_session(request: Request) -> UUID:
    return _check_role_session(request, "client")


def check_staff_session(request: Request) -> StaffIdentity:
    return StaffIdentity(actor_id=_check_role_session(request, "staff"))


def staff_client_metadata(request: Request) -> tuple[list[UUID], dict[UUID, str | None], dict[UUID, str]]:
    result = clients_call("/internal/v1/auth/staff/clients", cookies=_session_cookies(request))
    try:
        client_ids = result["client_ids"]
        if not isinstance(client_ids, list):
            raise TypeError("Expected a list of client IDs")
        ids = [UUID(client_id) for client_id in client_ids]
        origins = result.get("client_origins", {})
        if not isinstance(origins, dict):
            raise TypeError("Expected client origins mapping")
        labels = result.get("client_labels", {})
        if not isinstance(labels, dict):
            raise TypeError("Expected client labels mapping")
        return (ids, {cid: origins.get(str(cid)) if origins.get(str(cid)) == "synthetic_v1" else None for cid in ids},
                {cid: labels[str(cid)] for cid in ids if isinstance(labels.get(str(cid)), str) and labels[str(cid)]})
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ApiError(503, "PROFILE_SERVICE_UNAVAILABLE", "Сервис клиентов временно недоступен") from error


def staff_client_details(request: Request) -> tuple[list[UUID], dict[UUID, str | None]]:
    ids, origins, _ = staff_client_metadata(request)
    return ids, origins


def staff_client_ids(request: Request) -> list[UUID]:
    return staff_client_details(request)[0]


def require_staff_client(request: Request, client_id: UUID) -> None:
    if client_id not in staff_client_ids(request):
        raise ApiError(404, "NOT_FOUND", "Клиент не найден")


@dataclass(frozen=True)
class CampaignManager:
    actor_id: UUID
    role: str


def check_campaign_manager(request: Request) -> CampaignManager:
    actor_id, role = _session_identity(request)
    if role not in ("staff", "admin"):
        raise ApiError(403, "FORBIDDEN", "Нет доступа")
    return CampaignManager(actor_id=actor_id, role=role)


def fetch_campaign_scopes(actors: list[tuple[UUID, str]]) -> dict[tuple[UUID, str], set[UUID] | None]:
    """None means membership was explicitly denied, a transport failure raises 503."""
    unique = list(dict.fromkeys(actors))
    memberships = {}
    try:
        for start in range(0, len(unique), 100):
            batch = unique[start:start + 100]
            response = httpx.post(os.environ["CLIENTS_URL"] + "/internal/v1/auth/campaign-scopes",
                                  headers=internal_headers(), timeout=3,
                                  json={"actors": [{"actor_id": str(actor), "scope": scope} for actor, scope in batch]})
            response.raise_for_status()
            items = response.json()["items"]
            if not isinstance(items, list):
                raise ValueError("Invalid membership response")
            received = {}
            for item in items:
                key = UUID(item["actor_id"]), item["scope"]
                authorized, ids = item["authorized"], item["client_ids"]
                if key not in batch or key in received or type(authorized) is not bool or not isinstance(ids, list):
                    raise ValueError("Invalid membership item")
                if not authorized and ids:
                    raise ValueError("Unauthorized membership contains clients")
                received[key] = {UUID(cid) for cid in ids} if authorized else None
            if received.keys() != set(batch):
                raise ValueError("Incomplete membership response")
            memberships.update(received)
    except (httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError) as error:
        raise ApiError(503, "PROFILE_SERVICE_UNAVAILABLE", "Сервис клиентов временно недоступен") from error
    return memberships
