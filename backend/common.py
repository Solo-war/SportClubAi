import hmac
import os

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

COOKIE = "sportclub_session"


class ApiError(Exception):
    def __init__(self, status, code, message, fields=()):
        self.status = status
        self.payload = {"error": {"code": code, "message": message, "field_errors": list(fields)}}


def internal(request: Request):
    key = request.headers.get("X-Service-Key", "")
    if not hmac.compare_digest(key.encode(), os.environ["SERVICE_KEY"].encode()):
        raise ApiError(403, "FORBIDDEN", "Нет доступа")


def internal_headers():
    return {"X-Service-Key": os.environ["SERVICE_KEY"]}


def application():
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(ApiError)
    async def api_error(request, error):
        return JSONResponse(status_code=error.status, content=error.payload)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        fields = [
            {"field": str(item["loc"][1] if len(item["loc"]) > 1 else item["loc"][0]),
             "code": item["type"].upper()}
            for item in error.errors()
        ]
        return await api_error(request, ApiError(422, "INVALID_INPUT", "Проверьте данные запроса", fields))

    @app.middleware("http")
    async def check_origin(request, call_next):
        origin = request.headers.get("origin")
        allowed = os.environ.get("PUBLIC_ORIGIN", "").split(",")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin and origin not in allowed:
            return JSONResponse(status_code=403, content={"error": {
                "code": "FORBIDDEN", "message": "Недопустимый источник запроса", "field_errors": []
            }})
        return await call_next(request)

    return app
