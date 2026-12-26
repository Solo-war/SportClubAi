import os

from celery import Celery

redis_url = os.environ.get("REDIS_URL") or "redis://redis:6379/0"
beat_interval = float(os.environ.get("ENGAGEMENT_BEAT_INTERVAL_SECONDS") or "60")

celery_app = Celery(
    "engagement",
    broker=redis_url,
    backend=redis_url,
    include=["backend.engagement.tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "dispatch-due-campaigns": {
            "task": "engagement.dispatch_due_campaigns",
            "schedule": beat_interval,
        }
    },
)

app = celery_app
