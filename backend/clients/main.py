from backend.common import application
from backend.clients.auth import router

app = application()
app.include_router(router)
