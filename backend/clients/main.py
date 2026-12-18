from backend.clients.activity_consent import router as consent_router
from backend.clients.admin_api import router as admin_router
from backend.clients.auth import router as auth_router
from backend.clients.questionnaire import router as questionnaire_router
from backend.common import application

app = application()
app.include_router(auth_router)
app.include_router(questionnaire_router)
app.include_router(admin_router)
app.include_router(consent_router)
