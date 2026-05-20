"""Celery application + queue routing + periodic Beat schedule.

Queue layout (one worker per queue in compose):
    analysis    — heavy OpenAI vision/text generation (CPU+IO bound)
    report      — admin-triggered report regenerations
    after_photo — Replicate image generation
    telegram    — outgoing user-facing messages (latency sensitive)
    broadcast   — fan-out broadcasts, never blocks user-facing telegram queue
    maintenance — periodic cleanup, retention enforcement
"""
from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery(
    "bella_vladi",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=[
        "app.workers.tasks_analysis",
        "app.workers.tasks_report",
        "app.workers.tasks_after_photo",
        "app.workers.tasks_broadcast",
        "app.workers.tasks_telegram",
        "app.workers.tasks_maintenance",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_concurrency=settings.queue_concurrency,
    task_default_queue="default",
    task_routes={
        "app.workers.tasks_analysis.run_analysis_pipeline": {"queue": "analysis"},
        "app.workers.tasks_analysis.regenerate_protocol_copy_task": {"queue": "analysis"},
        "app.workers.tasks_analysis.regenerate_personal_insights_task": {"queue": "analysis"},
        "app.workers.tasks_analysis.regenerate_face_protocol_png_task": {"queue": "analysis"},
        "app.workers.tasks_report.regenerate_report_task": {"queue": "report"},
        "app.workers.tasks_after_photo.generate_after_photo_task": {"queue": "after_photo"},
        # Broadcast goes to its own queue so a big fan-out can't starve
        # latency-sensitive user-facing messages.
        "app.workers.tasks_broadcast.*": {"queue": "broadcast"},
        "app.workers.tasks_telegram.*": {"queue": "telegram"},
        "app.workers.tasks_maintenance.*": {"queue": "maintenance"},
    },
    task_track_started=True,
    task_time_limit=900,         # 15min hard limit; any task hung longer is killed
    task_soft_time_limit=720,    # 12min soft limit; task can clean up
    result_expires=settings.celery_result_expires_seconds,
    broker_connection_retry_on_startup=True,
    broker_pool_limit=10,
    # Beat schedule for periodic maintenance
    beat_schedule={
        "cleanup-old-photos": {
            "task": "app.workers.tasks_maintenance.cleanup_old_photos",
            "schedule": crontab(hour=3, minute=15),  # 03:15 UTC daily
            "options": {"queue": "maintenance"},
        },
        "cleanup-old-event-logs": {
            "task": "app.workers.tasks_maintenance.cleanup_event_logs",
            "schedule": crontab(hour=3, minute=30),
            "options": {"queue": "maintenance"},
        },
        "cleanup-old-ai-job-logs": {
            "task": "app.workers.tasks_maintenance.cleanup_ai_job_logs",
            "schedule": crontab(hour=3, minute=45),
            "options": {"queue": "maintenance"},
        },
    },
)
