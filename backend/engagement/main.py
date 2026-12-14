from fastapi import Response

from backend.common import application
from backend.engagement.db import check_db_ready
from backend.engagement.ingestion import router as ingestion_router
from backend.engagement.messages_api import router as messages_router
from backend.engagement.staff_api import router as staff_router

app = application()
app.include_router(ingestion_router)
app.include_router(messages_router)
app.include_router(staff_router)


@app.get("/health/ready")
def ready(response: Response):
    if not check_db_ready():
        response.status_code = 503
        return {"status": "not_ready", "reason": "DATABASE_UNAVAILABLE"}
    return {"status": "ready"}
